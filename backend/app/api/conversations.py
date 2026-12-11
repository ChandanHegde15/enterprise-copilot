"""Conversations, questions with grounded answers, and feedback (requirements R1, R2, R8, R9).

A conversation is private to the member who started it: other members of the workspace, and
everyone outside it, get the same 404 as for a conversation that does not exist.
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import case, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import limits
from app.answers import LLMDep
from app.answers.service import compose_answer, retrieve_evidence
from app.auth.deps import AppSettings, DbSession
from app.core.errors import NotFoundError, ServiceUnavailableError, UnprocessableError
from app.models import (
    AnswerStatus,
    Citation,
    Conversation,
    Feedback,
    Message,
    MessageRole,
    UsageKind,
)
from app.search import EmbedderDep, VectorStoreDep
from app.workspaces.access import MemberAccess, WorkspaceAccess

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}", tags=["conversations"])

DEFAULT_TITLE = "New conversation"
TITLE_FROM_QUESTION_CHARS = 80
LIST_LIMIT = 100


def _strip_required(value: str, what: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{what} must not be blank")
    return value


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str | None) -> str | None:
        return None if value is None else _strip_required(value, "title")


class QuestionIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)

    @field_validator("question")
    @classmethod
    def _question(cls, value: str) -> str:
        return _strip_required(value, "question")


class FeedbackIn(BaseModel):
    rating: Literal[1, -1]
    comment: str | None = Field(default=None, max_length=1000)

    @field_validator("comment")
    @classmethod
    def _comment(cls, value: str | None) -> str | None:
        return (value.strip() or None) if value is not None else None


class ConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ClaimOut(BaseModel):
    text: str
    sources: list[int]  # citation numbers


class CitationOut(BaseModel):
    number: int
    chunk_id: uuid.UUID | None  # None if the document was deleted since
    document_id: uuid.UUID | None
    filename: str
    page: int | None
    heading: str | None
    quote: str


class MessageOut(BaseModel):
    id: uuid.UUID
    role: MessageRole
    content: str
    status: AnswerStatus | None = None
    claims: list[ClaimOut] = []
    citations: list[CitationOut] = []
    model: str | None = None
    prompt_version: str | None = None
    search_mode: str | None = None
    latency_ms: int | None = None
    fallback_reason: str | None = None
    feedback: int | None = None  # the current user's rating
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class AskResponse(BaseModel):
    question: MessageOut
    answer: MessageOut


class FeedbackOut(BaseModel):
    message_id: uuid.UUID
    rating: int
    comment: str | None


# ----------------------------------------------------------------------------- routes


@router.post("/conversations", status_code=status.HTTP_201_CREATED, response_model=ConversationOut)
async def create_conversation(
    body: ConversationCreate, access: MemberAccess, db: DbSession
) -> Conversation:
    conversation = Conversation(
        workspace_id=access.workspace.id,
        user_id=access.user.id,
        title=body.title or DEFAULT_TITLE,
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return conversation


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(access: MemberAccess, db: DbSession) -> list[Conversation]:
    """The current user's conversations in this workspace, most recently active first."""
    rows = await db.scalars(
        select(Conversation)
        .where(
            Conversation.workspace_id == access.workspace.id,
            Conversation.user_id == access.user.id,
        )
        .order_by(Conversation.updated_at.desc(), Conversation.id)
        .limit(LIST_LIMIT)
    )
    return list(rows)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: uuid.UUID, access: MemberAccess, db: DbSession
) -> ConversationDetail:
    conversation = await _own_conversation(db, access, conversation_id)
    messages = list(
        await db.scalars(
            select(Message)
            .where(
                Message.workspace_id == access.workspace.id,
                Message.conversation_id == conversation.id,
            )
            # Questions sort before their answers if both carry the same timestamp.
            .order_by(Message.created_at, case((Message.role == MessageRole.USER, 0), else_=1))
        )
    )
    return ConversationDetail(
        **ConversationOut.model_validate(conversation, from_attributes=True).model_dump(),
        messages=await _messages_out(db, access, messages),
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID, access: MemberAccess, db: DbSession
) -> Response:
    conversation = await _own_conversation(db, access, conversation_id)
    await db.delete(conversation)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    response_model=AskResponse,
    responses={429: {"description": "Question rate limit reached (see Retry-After)"}},
)
async def ask(
    conversation_id: uuid.UUID,
    body: QuestionIn,
    access: MemberAccess,
    db: DbSession,
    embedder: EmbedderDep,
    store: VectorStoreDep,
    llm: LLMDep,
    settings: AppSettings,
) -> AskResponse:
    """Answer a question from the workspace's documents, with verified citations."""
    workspace_id = access.workspace.id
    conversation = await _own_conversation(db, access, conversation_id)
    await limits.consume(db, settings, access.user.id, UsageKind.QUESTION)
    asked_at = datetime.now(UTC)
    try:
        evidence = await retrieve_evidence(
            db, embedder, store, settings, workspace_id=workspace_id, question=body.question
        )
    except Exception as exc:
        logger.exception("retrieval failed", extra={"workspace_id": str(workspace_id)})
        raise ServiceUnavailableError("Search is temporarily unavailable.") from exc
    # Release the database connection while the model is generating (this can take a while).
    await db.commit()

    outcome = await compose_answer(llm, settings, question=body.question, evidence=evidence)

    has_messages = await db.scalar(
        select(Message.id).where(
            Message.workspace_id == workspace_id, Message.conversation_id == conversation.id
        )
    )
    if has_messages is None and conversation.title == DEFAULT_TITLE:
        conversation.title = _title_from(body.question)
    answered_at = max(datetime.now(UTC), asked_at)
    conversation.updated_at = answered_at

    question = Message(
        workspace_id=workspace_id,
        conversation_id=conversation.id,
        role=MessageRole.USER,
        content=body.question,
        created_at=asked_at,
    )
    answer = Message(
        workspace_id=workspace_id,
        conversation_id=conversation.id,
        role=MessageRole.ASSISTANT,
        content=outcome.content,
        status=outcome.status,
        claims=[{"text": c.text, "sources": list(c.sources)} for c in outcome.claims],
        model=outcome.model,
        prompt_version=outcome.prompt_version,
        search_mode=outcome.search_mode,
        latency_ms=outcome.latency_ms,
        fallback_reason=outcome.fallback_reason,
        audit=outcome.audit,
        created_at=answered_at,
    )
    db.add_all([question, answer])
    await db.flush()
    citations = [
        Citation(
            workspace_id=workspace_id,
            message_id=answer.id,
            number=source.number,
            chunk_id=source.hit.chunk_id,
            document_id=source.hit.document_id,
            filename=source.hit.filename,
            page=source.hit.page,
            heading=source.hit.heading,
            quote=source.quote,
        )
        for source in outcome.sources
    ]
    db.add_all(citations)
    await db.commit()
    return AskResponse(
        question=_message_out(question, [], None),
        answer=_message_out(answer, citations, None),
    )


@router.post("/messages/{message_id}/feedback", response_model=FeedbackOut)
async def give_feedback(
    message_id: uuid.UUID, body: FeedbackIn, access: MemberAccess, db: DbSession
) -> FeedbackOut:
    """Thumbs up (1) or down (-1) on an answer; sending again replaces the earlier vote."""
    message = await db.scalar(
        select(Message)
        .join(
            Conversation,
            (Conversation.id == Message.conversation_id)
            & (Conversation.workspace_id == Message.workspace_id),
        )
        .where(
            Message.id == message_id,
            Message.workspace_id == access.workspace.id,
            Conversation.user_id == access.user.id,
        )
    )
    if message is None:
        raise NotFoundError("Message not found.")
    if message.role is not MessageRole.ASSISTANT:
        raise UnprocessableError("Feedback can only be given on answers.")
    now = datetime.now(UTC)
    statement = insert(Feedback).values(
        message_id=message.id,
        user_id=access.user.id,
        workspace_id=access.workspace.id,
        rating=body.rating,
        comment=body.comment,
    )
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[Feedback.message_id, Feedback.user_id],
            set_={"rating": body.rating, "comment": body.comment, "updated_at": now},
        )
    )
    await db.commit()
    return FeedbackOut(message_id=message.id, rating=body.rating, comment=body.comment)


# ---------------------------------------------------------------------------- helpers


async def _own_conversation(
    db: AsyncSession, access: WorkspaceAccess, conversation_id: uuid.UUID
) -> Conversation:
    conversation = await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.workspace_id == access.workspace.id,
            Conversation.user_id == access.user.id,
        )
    )
    if conversation is None:
        raise NotFoundError("Conversation not found.")
    return conversation


def _title_from(question: str) -> str:
    title = " ".join(question.split())
    if len(title) <= TITLE_FROM_QUESTION_CHARS:
        return title
    return title[: TITLE_FROM_QUESTION_CHARS - 1].rstrip() + "…"


async def _messages_out(
    db: AsyncSession, access: WorkspaceAccess, messages: list[Message]
) -> list[MessageOut]:
    ids = [m.id for m in messages if m.role is MessageRole.ASSISTANT]
    citations: dict[uuid.UUID, list[Citation]] = defaultdict(list)
    ratings: dict[uuid.UUID, int] = {}
    if ids:
        for citation in await db.scalars(
            select(Citation)
            .where(Citation.workspace_id == access.workspace.id, Citation.message_id.in_(ids))
            .order_by(Citation.number)
        ):
            citations[citation.message_id].append(citation)
        rows = await db.execute(
            select(Feedback.message_id, Feedback.rating).where(
                Feedback.workspace_id == access.workspace.id,
                Feedback.user_id == access.user.id,
                Feedback.message_id.in_(ids),
            )
        )
        ratings = dict(rows.tuples().all())
    return [_message_out(m, citations.get(m.id, []), ratings.get(m.id)) for m in messages]


def _message_out(message: Message, citations: list[Citation], rating: int | None) -> MessageOut:
    return MessageOut(
        id=message.id,
        role=message.role,
        content=message.content,
        status=message.status,
        claims=[ClaimOut(**c) for c in message.claims or []],
        citations=[CitationOut.model_validate(c, from_attributes=True) for c in citations],
        model=message.model,
        prompt_version=message.prompt_version,
        search_mode=message.search_mode,
        latency_ms=message.latency_ms,
        fallback_reason=message.fallback_reason,
        feedback=rating,
        created_at=message.created_at,
    )
