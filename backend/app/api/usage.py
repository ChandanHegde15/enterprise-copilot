"""The signed-in user's fair-use quotas and rate limits (Module 10), for the usage bar."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app import limits
from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.models import UsageKind

router = APIRouter(prefix="/api/v1/usage", tags=["usage"])


class Meter(BaseModel):
    used: int
    limit: int


class UsageOut(BaseModel):
    """Quotas cover every workspace the user owns; rates count the last hour."""

    workspaces: Meter
    storage_bytes: Meter
    chunks: Meter
    questions_per_hour: Meter
    searches_per_hour: Meter
    uploads_per_hour: Meter
    sources_per_workspace: int
    sync_cooldown_minutes: int
    site_full: bool  # new uploads and syncs are paused for everyone


@router.get("", response_model=UsageOut)
async def get_usage(user: CurrentUser, db: DbSession, settings: AppSettings) -> UsageOut:
    owned = await limits.owner_usage(db, user.id)
    rates = await limits.rate_usage(db, user.id)
    return UsageOut(
        workspaces=Meter(used=owned.workspaces, limit=settings.max_workspaces_per_user),
        storage_bytes=Meter(used=owned.storage_bytes, limit=settings.user_storage_bytes),
        chunks=Meter(used=owned.chunks, limit=settings.user_max_chunks),
        questions_per_hour=Meter(used=rates[UsageKind.QUESTION], limit=settings.questions_per_hour),
        searches_per_hour=Meter(used=rates[UsageKind.SEARCH], limit=settings.searches_per_hour),
        uploads_per_hour=Meter(used=rates[UsageKind.UPLOAD], limit=settings.uploads_per_hour),
        sources_per_workspace=settings.max_sources_per_workspace,
        sync_cooldown_minutes=settings.sync_cooldown_minutes,
        site_full=await limits.site_full(db, settings),
    )
