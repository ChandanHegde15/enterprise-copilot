"""Signed answer tickets and the replayed browser reply (Module 11, unit tests)."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid

import pytest

from app.answers.client_model import (
    ReplayLLM,
    TicketError,
    evidence_digest,
    model_label,
    new_ticket,
    sign_ticket,
    verify_ticket,
)
from app.answers.llm import LLMError
from app.answers.service import Evidence, compose_answer
from app.models import AnswerStatus
from app.search.service import SearchHit, SearchMode
from tests.conftest import make_settings
from tests.fakes import cite_first_passage

SECRET = b"s" * 32
NOW = 1_800_000_000.0


def _hit(text: str = "Error code E4021 means the backup disk is full. Call IT.") -> SearchHit:
    return SearchHit(
        chunk_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        filename="handbook.md",
        ordinal=0,
        page=2,
        heading="Errors",
        text=text,
        score=0.83,
    )


def _ticket(hits: list[SearchHit] | None = None, ttl_s: int = 600):
    return new_ticket(
        workspace_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        question="What does E4021 mean?",
        search_query="What does E4021 mean?",
        hits=hits if hits is not None else [_hit()],
        search_mode="hybrid",
        evidence_score=0.71,
        retrieval_ms=40,
        kind="local",
        ttl_s=ttl_s,
        now=NOW,
    )


def test_signed_ticket_round_trips() -> None:
    ticket = _ticket()
    assert verify_ticket(sign_ticket(ticket, SECRET), SECRET, now=NOW + 1) == ticket


def test_ticket_from_another_server_is_refused() -> None:
    token = sign_ticket(_ticket(), b"o" * 32)
    with pytest.raises(TicketError, match="bad_signature"):
        verify_ticket(token, SECRET, now=NOW)


def test_tampered_payload_is_refused() -> None:
    """Swapping in another workspace (or more passages) breaks the signature."""
    token = sign_ticket(_ticket(), SECRET)
    payload, signature = token.split(".")
    body = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    body["workspace_id"] = str(uuid.uuid4())
    forged = base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b"=").decode()
    with pytest.raises(TicketError, match="bad_signature"):
        verify_ticket(f"{forged}.{signature}", SECRET, now=NOW)


def test_expired_ticket_is_refused() -> None:
    token = sign_ticket(_ticket(ttl_s=60), SECRET)
    verify_ticket(token, SECRET, now=NOW + 59)
    with pytest.raises(TicketError, match="expired"):
        verify_ticket(token, SECRET, now=NOW + 61)


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "x" * 40_000, "!!!.???"])
def test_malformed_tickets_are_refused(token: str) -> None:
    with pytest.raises(TicketError):
        verify_ticket(token, SECRET, now=NOW)


def test_digest_notices_changed_or_reordered_passages() -> None:
    a, b = _hit("First passage."), _hit("Second passage.")
    assert evidence_digest([a, b]) != evidence_digest([b, a])
    assert evidence_digest([a]) == evidence_digest([a])
    edited = SearchHit(
        chunk_id=a.chunk_id,
        document_id=a.document_id,
        filename=a.filename,
        ordinal=a.ordinal,
        page=a.page,
        heading=a.heading,
        text="First passage, edited.",
        score=a.score,
    )
    assert evidence_digest([a]) != evidence_digest([edited])


def test_model_label_marks_where_the_reply_was_written() -> None:
    assert model_label("local", "qwen3:4b") == "browser-local:qwen3:4b"
    assert model_label("cloud", "gpt\n-4o\x00") == "browser-cloud:gpt-4o"
    assert model_label("cloud", "   ") == "browser-cloud:unknown"
    assert len(model_label("local", "m" * 500)) == len("browser-local:") + 100


def _evidence(hit: SearchHit) -> Evidence:
    return Evidence(hits=[hit], mode=SearchMode.HYBRID, score=0.8, retrieval_ms=5)


def _messages_for(hit: SearchHit) -> list[dict[str, str]]:
    from app.answers.prompt import build_messages

    return build_messages("What does E4021 mean?", [hit])


def test_replayed_reply_goes_through_the_citation_checker() -> None:
    hit = _hit()
    good = ReplayLLM(
        model="browser-local:qwen", reply=cite_first_passage(_messages_for(hit)), error=None
    )
    outcome = asyncio.run(
        compose_answer(
            good, make_settings(), question="What does E4021 mean?", evidence=_evidence(hit)
        )
    )
    assert outcome.status is AnswerStatus.ANSWERED
    assert outcome.model == "browser-local:qwen"
    assert outcome.sources[0].hit.chunk_id == hit.chunk_id

    invented = json.dumps(
        {
            "claims": [
                {
                    "text": "Backups go to the moon.",
                    "citations": [{"id": "E1", "quote": "the moon base"}],
                }
            ]
        }
    )
    bad = ReplayLLM(model="browser-cloud:x", reply=invented, error=None)
    outcome = asyncio.run(
        compose_answer(
            bad, make_settings(), question="What does E4021 mean?", evidence=_evidence(hit)
        )
    )
    assert outcome.status is AnswerStatus.FALLBACK
    assert outcome.fallback_reason == "no_verified_citations"
    assert "moon" not in outcome.content


def test_browser_error_becomes_the_fallback() -> None:
    hit = _hit()
    llm = ReplayLLM(model="browser-local:qwen", reply=None, error="unreachable")
    with pytest.raises(LLMError):
        asyncio.run(llm.complete_json([]))
    outcome = asyncio.run(
        compose_answer(
            llm, make_settings(), question="What does E4021 mean?", evidence=_evidence(hit)
        )
    )
    assert (outcome.status, outcome.fallback_reason) == (AnswerStatus.FALLBACK, "model_unreachable")
