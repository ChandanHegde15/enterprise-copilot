"""Search a workspace's indexed documents (requirements R1, R3, R7)."""

from __future__ import annotations

import logging
import time
import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field, field_validator

from app import limits
from app.auth.deps import AppSettings, DbSession
from app.core.errors import ServiceUnavailableError
from app.models import UsageKind
from app.search import EmbedderDep, VectorStoreDep
from app.search.service import SearchMode, search
from app.workspaces.access import MemberAccess

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/search", tags=["search"])


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    mode: SearchMode = SearchMode.HYBRID
    top_k: int = Field(default=10, ge=1, le=50)

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value


class SearchHitOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    ordinal: int
    page: int | None
    heading: str | None
    text: str
    score: float


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    results: list[SearchHitOut]


@router.post(
    "",
    response_model=SearchResponse,
    responses={429: {"description": "Search rate limit reached (see Retry-After)"}},
)
async def search_workspace(
    body: SearchRequest,
    access: MemberAccess,
    db: DbSession,
    embedder: EmbedderDep,
    store: VectorStoreDep,
    settings: AppSettings,
) -> SearchResponse:
    """Return the most relevant passages, each with its document, page and heading."""
    await limits.consume(db, settings, access.user.id, UsageKind.SEARCH)
    started = time.perf_counter()
    try:
        result = await search(
            db,
            embedder,
            store,
            settings,
            workspace_id=access.workspace.id,
            query=body.query,
            mode=body.mode,
            top_k=body.top_k,
        )
    except Exception as exc:
        logger.exception("search failed", extra={"workspace_id": str(access.workspace.id)})
        raise ServiceUnavailableError("Search is temporarily unavailable.") from exc
    logger.info(
        "search",
        extra={
            "workspace_id": str(access.workspace.id),
            "mode": result.mode.value,
            "results": len(result.hits),
            "duration_ms": round((time.perf_counter() - started) * 1000),
        },
    )
    return SearchResponse(
        query=body.query,
        mode=result.mode,
        results=[SearchHitOut.model_validate(h, from_attributes=True) for h in result.hits],
    )
