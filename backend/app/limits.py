"""Fair-use limits for the public demo (Module 10).

Anyone with a Google account can sign in, so one person must not be able to fill the free
database and vector tiers or keep the small server busy for everyone else.

- **Quotas** belong to the workspace *owner* and cover every workspace they own: the number of
  workspaces, the size of uploaded files and the number of chunks (uploads and repositories).
  A member who adds content to someone else's workspace uses the owner's quota.
- **Rate limits** count a user's requests in the last hour (``usage_events`` rows, so they
  survive restarts). A refused request is not counted. A per-user advisory lock makes the
  count-then-record step exact even for parallel requests.
- **Site-wide stop**: when the total number of chunks reaches ``SITE_MAX_CHUNKS``, new uploads
  and syncs are refused for everyone. Reading, searching and asking keep working.
"""

from __future__ import annotations

import hashlib
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import case, delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import (
    ConflictError,
    PayloadTooLargeError,
    ServiceUnavailableError,
    TooManyRequestsError,
)
from app.models import (
    Document,
    Source,
    UsageEvent,
    UsageKind,
    Workspace,
    WorkspaceMember,
    WorkspaceRole,
)

RATE_WINDOW = timedelta(hours=1)
MB = 1024 * 1024

DEMO_FULL_MESSAGE = (
    "The demo is full: new uploads and repository syncs are paused for everyone. "
    "You can still read, search and ask questions about the documents already here."
)

_RATE_WORDS = {
    UsageKind.QUESTION: ("question", "asked"),
    UsageKind.SEARCH: ("search", "made"),
    UsageKind.UPLOAD: ("upload", "made"),
}


def count_of(count: int, noun: str) -> str:
    """'1 question', '30 questions', '2 searches'."""
    if count == 1:
        return f"{count} {noun}"
    return f"{count:,} {noun}es" if noun.endswith(("s", "sh", "ch")) else f"{count:,} {noun}s"


def rate_limit(settings: Settings, kind: UsageKind) -> int:
    return {
        UsageKind.QUESTION: settings.questions_per_hour,
        UsageKind.SEARCH: settings.searches_per_hour,
        UsageKind.UPLOAD: settings.uploads_per_hour,
    }[kind]


def wait_text(seconds: float) -> str:
    """'1 min', '12 min': always rounded up, never '0 min'."""
    return f"{max(1, math.ceil(seconds / 60))} min"


# ------------------------------------------------------------------------------ quotas


@dataclass(frozen=True)
class OwnerUsage:
    workspaces: int
    storage_bytes: int  # uploaded files (repository files are not stored)
    chunks: int  # uploads and repositories


async def workspace_owner(db: AsyncSession, workspace_id: uuid.UUID) -> uuid.UUID:
    """The owner's user id (the database guarantees exactly one owner per workspace)."""
    owner = await db.scalar(
        select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.role == WorkspaceRole.OWNER,
        )
    )
    if owner is None:  # pragma: no cover - prevented by the schema
        raise RuntimeError(f"workspace {workspace_id} has no owner")
    return owner


def _owned_workspaces(owner_id: uuid.UUID):
    return (
        select(WorkspaceMember.workspace_id)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(
            WorkspaceMember.user_id == owner_id,
            WorkspaceMember.role == WorkspaceRole.OWNER,
            Workspace.deleted_at.is_(None),
        )
    )


async def owner_usage(db: AsyncSession, owner_id: uuid.UUID) -> OwnerUsage:
    owned = _owned_workspaces(owner_id)
    workspaces = await db.scalar(select(func.count()).select_from(owned.subquery()))
    storage, chunks = (
        await db.execute(
            select(
                func.coalesce(
                    func.sum(case((Document.source_id.is_(None), Document.size_bytes), else_=0)),
                    0,
                ),
                func.coalesce(func.sum(Document.chunk_count), 0),
            ).where(Document.workspace_id.in_(owned))
        )
    ).one()
    return OwnerUsage(workspaces=workspaces or 0, storage_bytes=int(storage), chunks=int(chunks))


async def check_workspace_quota(db: AsyncSession, settings: Settings, user_id: uuid.UUID) -> None:
    usage = await owner_usage(db, user_id)
    limit = settings.max_workspaces_per_user
    if usage.workspaces >= limit:
        raise ConflictError(
            f"You can own up to {count_of(limit, 'workspace')} in this demo. "
            "Delete one you no longer need (Members page), or use an existing one.",
            extra={"limit": "workspaces", "used": usage.workspaces, "max": limit},
        )


def _quota_error(
    message_owner: str, *, is_owner: bool, limit: str, used: int, max_: int
) -> PayloadTooLargeError:
    if is_owner:
        return PayloadTooLargeError(
            message_owner, extra={"limit": limit, "used": used, "max": max_}
        )
    # A member does not see the owner's numbers (they cover the owner's other workspaces).
    return PayloadTooLargeError(
        "This workspace's owner has used their storage quota for this demo. "
        "Ask them to delete documents or sources they no longer need.",
        extra={"limit": limit},
    )


async def check_storage_quota(
    db: AsyncSession, settings: Settings, *, owner_id: uuid.UUID, is_owner: bool, new_bytes: int
) -> None:
    usage = await owner_usage(db, owner_id)
    limit = settings.user_storage_bytes
    if usage.storage_bytes + new_bytes > limit:
        raise _quota_error(
            f"Your uploaded files are limited to {settings.user_storage_mb} MB across all your "
            f"workspaces ({usage.storage_bytes / MB:.1f} MB used, this file "
            f"{new_bytes / MB:.1f} MB). Delete documents you no longer need to make room.",
            is_owner=is_owner,
            limit="storage",
            used=usage.storage_bytes,
            max_=limit,
        )


async def check_chunk_quota(
    db: AsyncSession, settings: Settings, *, owner_id: uuid.UUID, is_owner: bool, new_chunks: int
) -> None:
    """``new_chunks`` = 0 checks that there is any room left at all (before a sync)."""
    usage = await owner_usage(db, owner_id)
    limit = settings.user_max_chunks
    if usage.chunks + new_chunks > limit or usage.chunks >= limit:
        this = f", this file {new_chunks:,}" if new_chunks else ""
        raise _quota_error(
            f"Your documents are limited to {limit:,} passages across all your workspaces "
            f"({usage.chunks:,} used{this}). Delete documents or sources you no longer need.",
            is_owner=is_owner,
            limit="chunks",
            used=usage.chunks,
            max_=limit,
        )


async def chunk_room(db: AsyncSession, settings: Settings, workspace_id: uuid.UUID) -> int:
    """How many more chunks the workspace may gain: the smaller of the owner's and the site's."""
    usage = await owner_usage(db, await workspace_owner(db, workspace_id))
    site = await site_chunks(db)
    return max(0, min(settings.user_max_chunks - usage.chunks, settings.site_max_chunks - site))


async def check_source_count(db: AsyncSession, settings: Settings, workspace_id: uuid.UUID) -> None:
    count = await db.scalar(
        select(func.count()).select_from(Source).where(Source.workspace_id == workspace_id)
    )
    limit = settings.max_sources_per_workspace
    if (count or 0) >= limit:
        raise ConflictError(
            f"A workspace can have up to {count_of(limit, 'repository source')} in this demo. "
            "Delete one to add another.",
            extra={"limit": "sources", "used": count, "max": limit},
        )


# --------------------------------------------------------------------------- site-wide


async def site_chunks(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.coalesce(func.sum(Document.chunk_count), 0))) or 0)


async def site_full(db: AsyncSession, settings: Settings) -> bool:
    return await site_chunks(db) >= settings.site_max_chunks


async def check_site_room(db: AsyncSession, settings: Settings) -> None:
    if await site_full(db, settings):
        raise ServiceUnavailableError(DEMO_FULL_MESSAGE, extra={"limit": "site"})


# ------------------------------------------------------------------------- rate limits


def _lock_key(user_id: uuid.UUID, kind: UsageKind) -> int:
    digest = hashlib.sha256(f"usage:{user_id}:{kind.value}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def consume(
    db: AsyncSession, settings: Settings, user_id: uuid.UUID, kind: UsageKind
) -> None:
    """Count one request of ``kind`` for the user, or raise 429 if the hour's limit is used.

    Commits: call it before the request's own changes.
    """
    limit = rate_limit(settings, kind)
    now = datetime.now(UTC)
    since = now - RATE_WINDOW
    # Serialise this user's requests of this kind until the commit below.
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(user_id, kind)})
    count, oldest = (
        await db.execute(
            select(func.count(), func.min(UsageEvent.created_at)).where(
                UsageEvent.user_id == user_id,
                UsageEvent.kind == kind,
                UsageEvent.created_at > since,
            )
        )
    ).one()
    if count >= limit:
        # Nothing to save; committing ends the transaction (releasing the lock) without
        # expiring loaded objects, which a rollback would do.
        await db.commit()
        retry_after = (oldest + RATE_WINDOW - now).total_seconds() if oldest else 60
        noun, verb = _RATE_WORDS[kind]
        raise TooManyRequestsError(
            f"You have {verb} {count_of(limit, noun)} in the last hour, the limit for this demo. "
            f"Try again in {wait_text(retry_after)}.",
            retry_after_s=math.ceil(retry_after),
            extra={"limit": kind.value, "max": limit},
        )
    await db.execute(
        delete(UsageEvent).where(
            UsageEvent.user_id == user_id, UsageEvent.kind == kind, UsageEvent.created_at <= since
        )
    )
    db.add(UsageEvent(user_id=user_id, kind=kind, created_at=now))
    await db.commit()


async def rate_usage(db: AsyncSession, user_id: uuid.UUID) -> dict[UsageKind, int]:
    since = datetime.now(UTC) - RATE_WINDOW
    rows = await db.execute(
        select(UsageEvent.kind, func.count())
        .where(UsageEvent.user_id == user_id, UsageEvent.created_at > since)
        .group_by(UsageEvent.kind)
    )
    counts = {kind: 0 for kind in UsageKind}
    for kind, count in rows:
        counts[UsageKind(kind)] = count
    return counts


def sync_wait_s(settings: Settings, started_at: datetime | None, now: datetime) -> float:
    """Seconds until a source may be synced again (0: now)."""
    if started_at is None:
        return 0.0
    ready_at = started_at + timedelta(minutes=settings.sync_cooldown_minutes)
    return max(0.0, (ready_at - now).total_seconds())
