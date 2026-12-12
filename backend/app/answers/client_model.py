"""Answers written by the visitor's own model, called from their browser (Module 11).

The retrieval-augmented pipeline stays on the server; only the generation step moves:

1. ``prepare``: the server searches the workspace, applies the evidence gate and builds the
   prompt itself. It hands the browser that prompt plus an :class:`AnswerTicket`, signed with
   HMAC-SHA256, that records which passages (by ID, in order) the prompt contained.
2. The browser sends the prompt to the visitor's model (Ollama on their machine, or a cloud
   provider with their key; the key never reaches this server) and returns the raw reply.
3. ``complete``: the server verifies the ticket, reloads exactly those passages with the
   workspace filter, and runs the reply through the same :func:`compose_answer` as its own
   model, via :class:`ReplayLLM`: the same JSON parsing, citation checker and fallbacks. A reply
   cannot add passages, change the prompt or skip verification.

The server never calls an address the visitor typed, so there is no server-side request
forgery, and the visitor's model costs this deployment nothing.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from app.answers.llm import LLMError, strip_thinking
from app.search.service import SearchHit

TICKET_VERSION = 1
ModelKind = Literal["local", "cloud"]
# Errors the browser may report instead of a reply; each becomes fallback "model_<error>".
BrowserError = Literal[
    "timeout", "unreachable", "http_error", "bad_response", "empty_reply", "truncated"
]
# Stored model names say where the reply was generated.
MODEL_PREFIX: dict[str, str] = {"local": "browser-local", "cloud": "browser-cloud"}


class TicketError(ValueError):
    """The ticket is malformed, was not signed by this server, or has expired."""


@dataclass(frozen=True, slots=True)
class AnswerTicket:
    turn_id: str
    workspace_id: str
    conversation_id: str
    user_id: str
    question: str
    search_query: str
    evidence: list[tuple[str, float]]  # (chunk ID, search score) in prompt order: E1, E2…
    evidence_digest: str  # SHA-256 over the passage texts, to notice a changed passage
    search_mode: str
    evidence_score: float | None
    retrieval_ms: int
    kind: ModelKind
    issued_at: float  # Unix seconds (milliseconds precision)
    expires_at: int

    @property
    def chunk_ids(self) -> list[uuid.UUID]:
        return [uuid.UUID(cid) for cid, _ in self.evidence]


def evidence_digest(hits: Sequence[SearchHit]) -> str:
    sha = hashlib.sha256()
    for hit in hits:
        sha.update(str(hit.chunk_id).encode())
        sha.update(b"\0")
        sha.update(hit.text.encode())
        sha.update(b"\0")
    return sha.hexdigest()


def new_ticket(
    *,
    workspace_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID,
    question: str,
    search_query: str,
    hits: Sequence[SearchHit],
    search_mode: str,
    evidence_score: float | None,
    retrieval_ms: int,
    kind: ModelKind,
    ttl_s: int,
    now: float | None = None,
) -> AnswerTicket:
    issued = round(time.time() if now is None else now, 3)
    return AnswerTicket(
        turn_id=str(uuid.uuid4()),
        workspace_id=str(workspace_id),
        conversation_id=str(conversation_id),
        user_id=str(user_id),
        question=question,
        search_query=search_query,
        evidence=[(str(h.chunk_id), round(h.score, 6)) for h in hits],
        evidence_digest=evidence_digest(hits),
        search_mode=search_mode,
        evidence_score=evidence_score,
        retrieval_ms=retrieval_ms,
        kind=kind,
        issued_at=issued,
        expires_at=int(issued) + ttl_s,
    )


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signature(secret: bytes, payload: str) -> str:
    return _b64(hmac.new(secret, payload.encode(), hashlib.sha256).digest())


def sign_ticket(ticket: AnswerTicket, secret: bytes) -> str:
    """``<payload>.<signature>``, both base64url. The payload is readable, not secret: it
    holds only what the browser already knows (its own question and IDs)."""
    body = {"v": TICKET_VERSION, **asdict(ticket)}
    payload = _b64(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode())
    return f"{payload}.{_signature(secret, payload)}"


MAX_TICKET_CHARS = 32_000


def verify_ticket(token: str, secret: bytes, *, now: float | None = None) -> AnswerTicket:
    if not token or len(token) > MAX_TICKET_CHARS or token.count(".") != 1:
        raise TicketError("malformed")
    payload, signature = token.split(".")
    # Compare signatures before reading anything from the payload.
    if not hmac.compare_digest(signature, _signature(secret, payload)):
        raise TicketError("bad_signature")
    try:
        body = json.loads(_unb64(payload))
        if body.pop("v") != TICKET_VERSION:
            raise TicketError("version")
        body["evidence"] = [(str(cid), float(score)) for cid, score in body["evidence"]]
        ticket = AnswerTicket(**body)
    except TicketError:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise TicketError("malformed") from exc
    if (time.time() if now is None else now) > ticket.expires_at:
        raise TicketError("expired")
    return ticket


def model_label(kind: ModelKind, name: str) -> str:
    """``browser-local:qwen3:4b``: printable characters only, at most 120 in all."""
    clean = "".join(ch for ch in name if ch.isprintable()).strip()[:100] or "unknown"
    return f"{MODEL_PREFIX[kind]}:{clean}"


class ReplayLLM:
    """An :class:`~app.answers.llm.LLMProvider` that "generates" a reply already written by
    the visitor's model, so :func:`compose_answer` makes every decision exactly as for the
    server's own model (parse, verify citations, decline, fall back)."""

    def __init__(self, *, model: str, reply: str | None, error: str | None) -> None:
        self._model = model
        self._reply = reply
        self._error = error

    @property
    def model(self) -> str:
        return self._model

    async def complete_json(self, messages: list[dict[str, str]]) -> str:
        if self._error is not None:
            raise LLMError(self._error, "reported by the browser")
        content = strip_thinking(self._reply or "")
        if not content:
            raise LLMError("empty_reply")
        return content

    async def close(self) -> None:
        return None
