"""Answers from the visitor's own model, called by their browser (Module 11).

``POST …/messages/prepare`` does everything up to generation on the server: access, rate
limit, follow-up handling, search with the workspace filter, the evidence gate and the prompt.
If the evidence is too weak the answer ("not enough evidence") is stored and returned at once;
otherwise the browser gets the prompt, the passages (to show citations while the reply
streams) and a signed ticket.

``POST …/messages/complete`` takes the ticket back with the model's raw reply (or the error
the browser met). The server reloads the ticket's passages, checks the reply with the same
citation checker as its own model and stores the result. A ticket works once, only for the
user, workspace and conversation it was issued for, and for ``ANSWER_TOKEN_TTL_S`` seconds.

See :mod:`app.answers.client_model` for why this keeps the whole retrieval pipeline, and the
visitor's API key, where they belong.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from app import limits
from app.answers.client_model import (
    MAX_TICKET_CHARS,
    BrowserError,
    ModelKind,
    ReplayLLM,
    TicketError,
    evidence_digest,
    model_label,
    new_ticket,
    sign_ticket,
    verify_ticket,
)
from app.answers.prompt import build_messages, evidence_label
from app.answers.service import Evidence, compose_answer, weak_evidence_reason
from app.api.conversations import (
    AskResponse,
    QuestionIn,
    _own_conversation,
    _retrieve,
    _save_turn,
    _start_turn,
    _Turn,
    router,
)
from app.auth.deps import AppSettings, DbSession
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, UnprocessableError
from app.models import Message, UsageKind
from app.search import EmbedderDep, VectorStoreDep
from app.search.service import SearchMode, load_hits
from app.workspaces.access import MemberAccess

logger = logging.getLogger(__name__)

MAX_REPLY_CHARS = 20_000


class PrepareIn(QuestionIn):
    model_kind: ModelKind


class PromptMessage(BaseModel):
    role: Literal["system", "user"]
    content: str


class EvidenceOut(BaseModel):
    id: str  # the label the prompt uses: E1, E2…
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    page: int | None
    heading: str | None
    text: str


class PrepareResponse(BaseModel):
    """Either ``answer`` (decided without a model) or everything the browser needs."""

    answer: AskResponse | None = None
    ticket: str | None = None
    messages: list[PromptMessage] = []
    evidence: list[EvidenceOut] = []
    expires_in: int | None = None  # seconds


class CompleteIn(BaseModel):
    ticket: str = Field(min_length=1, max_length=MAX_TICKET_CHARS)
    reply: str | None = Field(default=None, max_length=MAX_REPLY_CHARS)
    model: str = Field(min_length=1, max_length=100)
    error: BrowserError | None = None


def _secret(request: Request) -> bytes:
    return request.app.state.answer_token_secret


@router.post(
    "/conversations/{conversation_id}/messages/prepare",
    response_model=PrepareResponse,
    responses={
        403: {"description": "Cloud models are not allowed in this workspace"},
        429: {"description": "Question rate limit reached (see Retry-After)"},
    },
)
async def prepare_browser_answer(
    conversation_id: uuid.UUID,
    body: PrepareIn,
    request: Request,
    access: MemberAccess,
    db: DbSession,
    embedder: EmbedderDep,
    store: VectorStoreDep,
    settings: AppSettings,
) -> PrepareResponse:
    """Search and build the prompt for an answer the browser's model will write."""
    conversation = await _own_conversation(db, access, conversation_id)
    if body.model_kind == "cloud" and not access.workspace.allow_cloud_models:
        raise ForbiddenError(
            "The workspace owner has not allowed cloud models here. Use your local model, "
            "or answer without a model."
        )
    await limits.consume(db, settings, access.user.id, UsageKind.QUESTION)
    turn = await _start_turn(db, conversation, body.question)
    evidence = await _retrieve(db, embedder, store, settings, turn)

    if weak_evidence_reason(evidence, settings) is not None:
        # Nothing for a model to read: answer now, exactly as without a model.
        outcome = await compose_answer(
            None,
            settings,
            question=body.question,
            evidence=evidence,
            search_query=turn.search_query,
        )
        return PrepareResponse(answer=await _save_turn(db, conversation, turn, outcome))
    await db.commit()

    ticket = new_ticket(
        workspace_id=access.workspace.id,
        conversation_id=conversation.id,
        user_id=access.user.id,
        question=body.question,
        search_query=turn.search_query,
        hits=evidence.hits,
        search_mode=evidence.mode.value,
        evidence_score=evidence.score,
        retrieval_ms=evidence.retrieval_ms,
        kind=body.model_kind,
        ttl_s=settings.answer_token_ttl_s,
    )
    messages = build_messages(body.question, evidence.hits, turn.history)
    return PrepareResponse(
        ticket=sign_ticket(ticket, _secret(request)),
        messages=[PromptMessage(**m) for m in messages],  # type: ignore[arg-type]
        evidence=[
            EvidenceOut(
                id=evidence_label(i),
                chunk_id=hit.chunk_id,
                document_id=hit.document_id,
                filename=hit.filename,
                page=hit.page,
                heading=hit.heading,
                text=hit.text,
            )
            for i, hit in enumerate(evidence.hits)
        ],
        expires_in=settings.answer_token_ttl_s,
    )


@router.post(
    "/conversations/{conversation_id}/messages/complete",
    status_code=status.HTTP_201_CREATED,
    response_model=AskResponse,
    responses={
        409: {"description": "This ticket was already used"},
        422: {"description": "The ticket is invalid or has expired"},
    },
)
async def complete_browser_answer(
    conversation_id: uuid.UUID,
    body: CompleteIn,
    request: Request,
    access: MemberAccess,
    db: DbSession,
    settings: AppSettings,
) -> AskResponse:
    """Check the browser model's reply against the ticket's passages and store the answer."""
    conversation = await _own_conversation(db, access, conversation_id)
    try:
        ticket = verify_ticket(body.ticket, _secret(request))
    except TicketError as exc:
        raise UnprocessableError(
            "This answer took too long or its ticket is not valid. Ask the question again."
        ) from exc
    if (
        ticket.workspace_id != str(access.workspace.id)
        or ticket.conversation_id != str(conversation.id)
        or ticket.user_id != str(access.user.id)
    ):
        raise NotFoundError("Conversation not found.")  # same as for any other conversation

    # One answer per ticket: the lock makes check-then-save exact for concurrent requests.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 11))"),
        {"key": f"turn:{ticket.turn_id}"},
    )
    used = await db.scalar(
        select(Message.id).where(
            Message.workspace_id == access.workspace.id,
            Message.conversation_id == conversation.id,
            Message.audit["turn_id"].astext == ticket.turn_id,
        )
    )
    if used is not None:
        raise ConflictError("This answer was already saved.")

    hits = await load_hits(
        db,
        access.workspace.id,
        list(zip(ticket.chunk_ids, (s for _, s in ticket.evidence), strict=True)),
    )
    error: str | None = body.error
    if len(hits) != len(ticket.evidence) or evidence_digest(hits) != ticket.evidence_digest:
        # A passage was deleted or changed: the reply's E-labels no longer match.
        error = "evidence_changed"
    evidence = Evidence(
        hits=hits,
        mode=SearchMode(ticket.search_mode),
        score=ticket.evidence_score,
        retrieval_ms=ticket.retrieval_ms,
    )
    llm = ReplayLLM(model=model_label(ticket.kind, body.model), reply=body.reply, error=error)
    outcome = await compose_answer(
        llm, settings, question=ticket.question, evidence=evidence, search_query=ticket.search_query
    )
    outcome.audit.update(
        {"turn_id": ticket.turn_id, "generated_in": "browser", "model_kind": ticket.kind}
    )
    outcome.latency_ms = ticket.retrieval_ms + round((time.time() - ticket.issued_at) * 1000)

    earlier = await db.scalar(
        select(func.count())
        .select_from(Message)
        .where(
            Message.workspace_id == access.workspace.id, Message.conversation_id == conversation.id
        )
    )
    turn = _Turn(
        workspace_id=access.workspace.id,
        question=ticket.question,
        search_query=ticket.search_query,
        history=None,
        asked_at=datetime.fromtimestamp(ticket.issued_at, UTC),
        first=not earlier,
    )
    logger.info(
        "browser answer",
        extra={
            "kind": ticket.kind,
            "status": outcome.status.value,
            "reason": outcome.fallback_reason,
        },
    )
    return await _save_turn(db, conversation, turn, outcome)
