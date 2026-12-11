"""The answer pipeline (FINAL_PLAN.md §3, steps 2–7).

1. :func:`retrieve_evidence`: search the workspace and measure how strong the evidence is.
2. :func:`compose_answer`: decide between
   - **insufficient evidence** (R2): the best passage is not similar enough to the question,
     or the model says the passages do not answer it; the model is not trusted to guess;
   - **answered** (R1): the model's JSON reply, keeping only claims whose citations pass the
     checker;
   - **fallback** (R9): the model is off, unreachable, slow, or produced nothing verifiable,
     so the best passages are quoted instead.

The two steps are separate so the caller can release its database connection while the model
is generating. Every outcome carries its audit trail (R8).
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.answers.citations import CheckedAnswer, Source, VerifiedClaim, check_citations
from app.answers.extractive import extractive_answer
from app.answers.llm import LLMError, LLMProvider
from app.answers.prompt import PROMPT_VERSION, InvalidAnswerError, build_messages, parse_answer
from app.core.config import Settings
from app.core.memory import peak_rss_mb
from app.models import AnswerStatus
from app.search.embeddings import Embedder
from app.search.service import SearchHit, SearchMode, best_dense_score, search
from app.search.vector_store import VectorStore

logger = logging.getLogger(__name__)

EXTRACTIVE_MODEL = "extractive"
INSUFFICIENT_EVIDENCE_TEXT = (
    "I couldn't find enough evidence in this workspace's documents to answer that. "
    "Try rephrasing the question, or add the documents that cover it."
)


@dataclass(frozen=True, slots=True)
class Evidence:
    hits: list[SearchHit]
    mode: SearchMode
    score: float | None  # best cosine similarity in the workspace; None if nothing indexed
    retrieval_ms: int


@dataclass(slots=True)
class AnswerOutcome:
    status: AnswerStatus
    content: str
    claims: list[VerifiedClaim]
    sources: list[Source]
    model: str | None
    prompt_version: str | None
    search_mode: str
    fallback_reason: str | None
    latency_ms: int
    audit: dict[str, Any] = field(default_factory=dict)


async def retrieve_evidence(
    db: AsyncSession,
    embedder: Embedder,
    store: VectorStore,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    question: str,
) -> Evidence:
    started = time.perf_counter()
    result = await search(
        db,
        embedder,
        store,
        settings,
        workspace_id=workspace_id,
        query=question,
        mode=SearchMode(settings.answer_search_mode),
        top_k=settings.answer_top_k,
    )
    score = await best_dense_score(embedder, store, workspace_id=workspace_id, query=question)
    return Evidence(
        hits=result.hits,
        mode=result.mode,
        score=score,
        retrieval_ms=_ms_since(started),
    )


async def compose_answer(
    llm: LLMProvider | None, settings: Settings, *, question: str, evidence: Evidence
) -> AnswerOutcome:
    started = time.perf_counter()
    audit: dict[str, Any] = {
        "retrieval_ms": evidence.retrieval_ms,
        "evidence_score": None if evidence.score is None else round(evidence.score, 4),
        "min_evidence_score": settings.min_evidence_score,
        "evidence": [
            {"chunk_id": str(h.chunk_id), "score": round(h.score, 4)} for h in evidence.hits
        ],
    }

    def finish(
        status: AnswerStatus,
        checked: CheckedAnswer | None,
        *,
        model: str | None,
        reason: str | None = None,
    ) -> AnswerOutcome:
        audit["generation_ms"] = _ms_since(started)
        content = INSUFFICIENT_EVIDENCE_TEXT if checked is None else checked.render()
        outcome = AnswerOutcome(
            status=status,
            content=content,
            claims=[] if checked is None else checked.claims,
            sources=[] if checked is None else checked.sources,
            model=model,
            prompt_version=PROMPT_VERSION if model not in (None, EXTRACTIVE_MODEL) else None,
            search_mode=evidence.mode.value,
            fallback_reason=reason,
            latency_ms=evidence.retrieval_ms + audit["generation_ms"],
            audit=audit,
        )
        logger.info(
            "answer",
            extra={
                "status": status.value,
                "reason": reason,
                "model": model,
                "sources": len(outcome.sources),
                "rejected_citations": len(audit.get("rejected_citations", [])),
                "evidence_score": audit["evidence_score"],
                "duration_ms": outcome.latency_ms,
                "peak_rss_mb": peak_rss_mb(),
            },
        )
        return outcome

    # Step 4: weak evidence → "insufficient evidence" without asking the model to guess.
    if not evidence.hits:
        return finish(AnswerStatus.INSUFFICIENT_EVIDENCE, None, model=None, reason="no_passages")
    if evidence.score is None or evidence.score < settings.min_evidence_score:
        return finish(AnswerStatus.INSUFFICIENT_EVIDENCE, None, model=None, reason="weak_evidence")

    def fallback(reason: str) -> AnswerOutcome:
        checked = extractive_answer(question, evidence.hits)
        return finish(AnswerStatus.FALLBACK, checked, model=EXTRACTIVE_MODEL, reason=reason)

    if llm is None:
        return fallback("llm_disabled")

    # Step 5: the model drafts claims with evidence IDs and quotes.
    try:
        raw = await llm.complete_json(build_messages(question, evidence.hits))
        draft = parse_answer(raw)
    except LLMError as exc:
        logger.warning("model unavailable", extra={"reason": exc.reason, "model": llm.model})
        return fallback(f"model_{exc.reason}")
    except InvalidAnswerError:
        logger.warning("model reply unusable", extra={"model": llm.model})
        return fallback("model_invalid_json")
    audit["model_ms"] = _ms_since(started)

    if draft.insufficient_evidence:
        return finish(
            AnswerStatus.INSUFFICIENT_EVIDENCE, None, model=llm.model, reason="model_declined"
        )

    # Step 6: code verifies every citation; unverifiable claims are dropped.
    checked = check_citations(draft, evidence.hits)
    audit["rejected_citations"] = [
        {"evidence_id": r.evidence_id[:20], "reason": r.reason} for r in checked.rejected
    ]
    audit["removed_claims"] = checked.removed_claims
    if not checked.claims:
        return fallback("no_verified_citations")
    # Small models sometimes answer "the documents do not mention X" instead of declining.
    if all(_ABSENCE.search(claim.text) for claim in checked.claims):
        return finish(
            AnswerStatus.INSUFFICIENT_EVIDENCE, None, model=llm.model, reason="model_no_answer"
        )
    return finish(AnswerStatus.ANSWERED, checked, model=llm.model)


# A claim that only says the evidence is silent ("does not mention", "is not specified").
_ABSENCE = re.compile(
    r"\b(?:does|do|did)\s*(?:not|n't)\s+(?:mention|specify|state|say|contain|provide|include|"
    r"cover|address|describe)\b|\b(?:does|do)\s*(?:not|n't)\s+have\s+(?:a|an|any)\s+"
    r"(?:specified|specific|stated|documented|defined)\b|\bnot\s+(?:specified|mentioned|stated|covered|addressed|"
    r"described)\b|\bno\s+(?:information|mention|details?)\s+(?:about|on|of|regarding)\b",
    re.IGNORECASE,
)


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
