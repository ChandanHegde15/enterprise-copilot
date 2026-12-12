"""Sources: public GitHub repositories kept in sync as documents (requirements R5, R6, R11).

Adding a source starts its first sync in the background; ``POST .../sync`` syncs it again
(manual sync: only what changed since the last commit is downloaded and embedded). Deleting a
source removes every document it brought in, with their vectors and stored files.

Any member can add, list and sync sources; changing or deleting one is for the member who
added it or the workspace owner (the same rule as deleting a document). Every query filters by
``workspace_id``, so another workspace's source behaves exactly like a missing one (404).
"""

from __future__ import annotations

import logging
import math
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import limits
from app.auth.deps import AppSettings, DbSession
from app.connectors.github import (
    DEFAULT_GLOBS,
    GitHubClient,
    GitHubError,
    parse_repository,
    validate_glob,
    validate_ref,
)
from app.connectors.sync import SourceSyncer
from app.core.config import Settings
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    TooManyRequestsError,
    UnprocessableError,
)
from app.ingestion.lifecycle import purge_document
from app.models import Document, Source, SourceStatus
from app.search import VectorStoreDep
from app.storage import StorageDep
from app.workspaces.access import MemberAccess, WorkspaceAccess

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/sources", tags=["sources"])

# A sync that has said "syncing" for this long is assumed dead (e.g. the server restarted),
# so it can be started again or the source deleted.
SYNC_STALE_AFTER = timedelta(minutes=30)
MAX_GLOBS = 10


def get_github(request: Request) -> GitHubClient:
    return request.app.state.github


def get_syncer(request: Request) -> SourceSyncer:
    return request.app.state.syncer


GitHubDep = Annotated[GitHubClient, Depends(get_github)]
SyncerDep = Annotated[SourceSyncer, Depends(get_syncer)]


def _check_globs(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if not 1 <= len(value) <= MAX_GLOBS:
        raise ValueError(f"give between 1 and {MAX_GLOBS} include globs")
    return list(dict.fromkeys(validate_glob(g) for g in value))


class SourceCreate(BaseModel):
    repository: str = Field(
        max_length=300, description="'owner/name' or https://github.com/owner/name"
    )
    ref: str | None = Field(
        default=None, description="Branch, tag or commit SHA (default: the default branch)"
    )
    include_globs: list[str] = Field(default_factory=lambda: list(DEFAULT_GLOBS))

    @field_validator("repository")
    @classmethod
    def _repository(cls, value: str) -> str:
        owner, name = parse_repository(value)
        return f"{owner}/{name}"

    @field_validator("ref")
    @classmethod
    def _ref(cls, value: str | None) -> str | None:
        return None if value is None else validate_ref(value)

    @field_validator("include_globs")
    @classmethod
    def _globs(cls, value: list[str]) -> list[str]:
        return _check_globs(value) or list(DEFAULT_GLOBS)


class SourceUpdate(BaseModel):
    ref: str | None = None
    include_globs: list[str] | None = None
    # Module 12: sync again automatically every AUTO_SYNC_INTERVAL_HOURS.
    auto_sync: bool | None = None

    @field_validator("ref")
    @classmethod
    def _ref(cls, value: str | None) -> str | None:
        return None if value is None else validate_ref(value)

    @field_validator("include_globs")
    @classmethod
    def _globs(cls, value: list[str] | None) -> list[str] | None:
        return _check_globs(value)


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str = "github"
    repository: str
    url: str
    ref: str
    include_globs: list[str]
    status: SourceStatus
    error: str | None
    last_commit_sha: str | None
    last_synced_at: datetime | None
    file_count: int
    last_sync: dict[str, Any] | None
    created_by: uuid.UUID | None
    created_at: datetime
    auto_sync: bool = False
    # When the next automatic sync is due (None when automatic sync is off). The server runs
    # it at its next upkeep pass after this time, while it is awake.
    next_auto_sync_at: datetime | None = None


def _out(source: Source, settings: Settings) -> SourceOut:
    repository = f"{source.repo_owner}/{source.repo_name}"
    return SourceOut(
        id=source.id,
        repository=repository,
        url=f"https://github.com/{repository}",
        ref=source.ref,
        include_globs=list(source.include_globs),
        status=source.status,
        error=source.error,
        last_commit_sha=source.last_commit_sha,
        last_synced_at=source.last_synced_at,
        file_count=source.file_count,
        last_sync=source.last_sync,
        created_by=source.created_by,
        created_at=source.created_at,
        auto_sync=source.auto_sync,
        next_auto_sync_at=_next_auto_sync(source, settings),
    )


def _next_auto_sync(source: Source, settings: Settings) -> datetime | None:
    if not source.auto_sync:
        return None
    if source.sync_started_at is None:
        return datetime.now(UTC)
    return source.sync_started_at + timedelta(hours=settings.auto_sync_interval_hours)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SourceOut,
    responses={
        409: {"description": "Already a source, or the workspace has the maximum of sources"},
        413: {"description": "The owner's passage quota is used"},
        503: {"description": "The demo is full: new syncs are paused"},
    },
)
async def create_source(
    body: SourceCreate,
    access: MemberAccess,
    db: DbSession,
    github: GitHubDep,
    syncer: SyncerDep,
    settings: AppSettings,
    background: BackgroundTasks,
) -> SourceOut:
    """Add a public GitHub repository; its first sync starts in the background."""
    access.require_contributor()
    owner, name = body.repository.split("/")
    workspace_id = access.workspace.id
    if await _find_repo(db, workspace_id, owner, name) is not None:
        raise _duplicate_repo()
    await _check_room(db, settings, access)
    await limits.check_source_count(db, settings, workspace_id)
    try:
        info = await github.repository(owner, name)
    except GitHubError as exc:
        raise _github_problem(exc) from exc
    if info.private:
        raise UnprocessableError("Only public repositories are supported.")

    source = Source(
        workspace_id=workspace_id,
        created_by=access.user.id,
        repo_owner=owner,
        repo_name=name,
        ref=body.ref or info.default_branch,
        include_globs=body.include_globs,
        status=SourceStatus.SYNCING,
        sync_started_at=datetime.now(UTC),
    )
    db.add(source)
    try:
        await db.commit()
    except IntegrityError as exc:  # lost a race with the same repository
        await db.rollback()
        raise _duplicate_repo() from exc
    await db.refresh(source)
    logger.info(
        "source added",
        extra={
            "workspace_id": str(workspace_id),
            "source_id": str(source.id),
            "repository": body.repository,
        },
    )
    background.add_task(syncer.sync_source, workspace_id, source.id)
    return _out(source, settings)


@router.get("", response_model=list[SourceOut])
async def list_sources(
    access: MemberAccess, db: DbSession, settings: AppSettings
) -> list[SourceOut]:
    rows = await db.scalars(
        select(Source)
        .where(Source.workspace_id == access.workspace.id)
        .order_by(Source.created_at.desc(), Source.id)
    )
    return [_out(s, settings) for s in rows]


@router.get("/{source_id}", response_model=SourceOut)
async def get_source(
    source_id: uuid.UUID, access: MemberAccess, db: DbSession, settings: AppSettings
) -> SourceOut:
    return _out(await _get_source(db, access, source_id), settings)


@router.patch("/{source_id}", response_model=SourceOut)
async def update_source(
    source_id: uuid.UUID,
    body: SourceUpdate,
    access: MemberAccess,
    db: DbSession,
    settings: AppSettings,
) -> SourceOut:
    """Change the ref or the include globs (the next sync applies the change), or turn
    automatic sync on or off."""
    source = await _get_source(db, access, source_id)
    _require_manager(access, source)
    changes_files = body.ref is not None or body.include_globs is not None
    if changes_files and _is_syncing(source):
        raise ConflictError("The source is syncing. Try again when the sync has finished.")
    if body.auto_sync is not None:
        source.auto_sync = body.auto_sync
    if body.ref is not None:
        source.ref = body.ref
    if body.include_globs is not None:
        source.include_globs = body.include_globs
    await db.commit()
    await db.refresh(source)
    return _out(source, settings)


@router.post(
    "/{source_id}/sync",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=SourceOut,
    responses={
        409: {"description": "A sync of this source is already running"},
        413: {"description": "The owner's passage quota is used"},
        429: {"description": "Synced too recently (see Retry-After)"},
        503: {"description": "The demo is full: new syncs are paused"},
    },
)
async def sync_source(
    source_id: uuid.UUID,
    access: MemberAccess,
    db: DbSession,
    syncer: SyncerDep,
    settings: AppSettings,
    background: BackgroundTasks,
) -> SourceOut:
    """Sync again: only files whose content changed since the last sync are processed."""
    access.require_contributor()
    source = await _get_source(db, access, source_id)
    if _is_syncing(source):
        raise _already_syncing()
    now = datetime.now(UTC)
    wait = limits.sync_wait_s(settings, source.sync_started_at, now)
    if wait > 0:
        raise _cooldown(settings, wait)
    await _check_room(db, settings, access)
    cooldown = timedelta(minutes=settings.sync_cooldown_minutes)
    # Atomic claim: two requests at the same moment cannot both start a sync.
    claimed = await db.execute(
        update(Source)
        .where(
            Source.id == source.id,
            Source.workspace_id == access.workspace.id,
            or_(
                Source.status != SourceStatus.SYNCING,
                Source.sync_started_at.is_(None),
                Source.sync_started_at < now - SYNC_STALE_AFTER,
            ),
            or_(Source.sync_started_at.is_(None), Source.sync_started_at <= now - cooldown),
        )
        .values(status=SourceStatus.SYNCING, sync_started_at=now, error=None)
    )
    await db.commit()
    if claimed.rowcount == 0:
        raise _already_syncing()
    await db.refresh(source)
    background.add_task(syncer.sync_source, access.workspace.id, source.id)
    return _out(source, settings)


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_source(
    source_id: uuid.UUID,
    access: MemberAccess,
    db: DbSession,
    storage: StorageDep,
    store: VectorStoreDep,
) -> Response:
    """Delete the source and every document it brought in (files, vectors, rows)."""
    source = await _get_source(db, access, source_id)
    _require_manager(access, source)
    if _is_syncing(source):
        raise ConflictError("The source is syncing. Try again when the sync has finished.")
    workspace_id = access.workspace.id
    documents = (
        await db.execute(
            select(Document.id, Document.storage_key).where(
                Document.workspace_id == workspace_id, Document.source_id == source.id
            )
        )
    ).all()
    for document in documents:
        await purge_document(
            db,
            storage,
            store,
            workspace_id=workspace_id,
            document_id=document.id,
            storage_key=document.storage_key,
        )
    await db.delete(source)
    await db.commit()
    logger.info(
        "source deleted",
        extra={
            "workspace_id": str(workspace_id),
            "source_id": str(source_id),
            "documents": len(documents),
        },
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------- helpers


async def _get_source(db: AsyncSession, access: WorkspaceAccess, source_id: uuid.UUID) -> Source:
    source = await db.scalar(
        select(Source).where(Source.id == source_id, Source.workspace_id == access.workspace.id)
    )
    if source is None:
        raise NotFoundError("Source not found.")
    return source


async def _find_repo(
    db: AsyncSession, workspace_id: uuid.UUID, owner: str, name: str
) -> uuid.UUID | None:
    return await db.scalar(
        select(Source.id).where(
            Source.workspace_id == workspace_id,
            Source.repo_owner == owner,
            Source.repo_name == name,
        )
    )


def _require_manager(access: WorkspaceAccess, source: Source) -> None:
    if not access.can_contribute or (source.created_by != access.user.id and not access.is_admin):
        raise ForbiddenError(
            "Only the member who added the source, an admin or the owner can do this."
        )


def _is_syncing(source: Source) -> bool:
    return (
        source.status is SourceStatus.SYNCING
        and source.sync_started_at is not None
        and source.sync_started_at > datetime.now(UTC) - SYNC_STALE_AFTER
    )


async def _check_room(db: AsyncSession, settings: AppSettings, access: WorkspaceAccess) -> None:
    """A sync may add passages: refuse it up front when there is no room at all."""
    await limits.check_site_room(db, settings)
    owner_id = await limits.workspace_owner(db, access.workspace.id)
    await limits.check_chunk_quota(
        db, settings, owner_id=owner_id, is_owner=access.is_owner, new_chunks=0
    )


def _already_syncing() -> ConflictError:
    return ConflictError("A sync of this source is already running.")


def _cooldown(settings: AppSettings, wait_s: float) -> TooManyRequestsError:
    return TooManyRequestsError(
        f"A source can be synced once every {settings.sync_cooldown_minutes} min in this demo. "
        f"Try again in {limits.wait_text(wait_s)}.",
        retry_after_s=math.ceil(wait_s),
        extra={"limit": "sync"},
    )


def _duplicate_repo() -> ConflictError:
    return ConflictError("This repository is already a source of the workspace.")


def _github_problem(exc: GitHubError) -> Exception:
    if exc.reason == "not_found":
        return UnprocessableError(exc.message)
    return ServiceUnavailableError(exc.message)
