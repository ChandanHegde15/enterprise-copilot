"""Workspaces and their members."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError

from app import limits
from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.types import Email
from app.models import (
    Conversation,
    Source,
    SourceStatus,
    User,
    Workspace,
    WorkspaceMember,
    WorkspaceRole,
)
from app.search import VectorStoreDep
from app.storage import StorageDep
from app.workspaces.access import MemberAccess, WorkspaceAccess
from app.workspaces.lifecycle import purge_workspace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/workspaces", tags=["workspaces"])


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("name must not be blank")
    return value


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    # Left out: the creator's organization from their profile.
    organization: str | None = Field(default=None, max_length=120)

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        return _clean_name(value)


class WorkspaceUpdate(BaseModel):
    """Owner settings; fields left out are kept."""

    name: str | None = Field(default=None, min_length=1, max_length=80)
    organization: str | None = Field(default=None, max_length=120)  # "" clears it
    allow_cloud_models: bool | None = None

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)


class WorkspaceOut(BaseModel):
    id: uuid.UUID
    name: str
    role: WorkspaceRole
    created_at: datetime
    organization: str | None = None
    # Members may answer with their own cloud model (API key in their browser).
    allow_cloud_models: bool = False


# Roles that can be given to a person; ownership moves only through a transfer.
AssignableRole = Literal[WorkspaceRole.ADMIN, WorkspaceRole.MEMBER, WorkspaceRole.VIEWER]


class MemberAdd(BaseModel):
    email: Email
    role: AssignableRole = WorkspaceRole.MEMBER


class MemberRoleUpdate(BaseModel):
    role: AssignableRole


class OwnershipTransfer(BaseModel):
    user_id: uuid.UUID


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str | None
    role: WorkspaceRole
    joined_at: datetime
    organization: str | None = None  # from the member's own profile
    job_title: str | None = None  # from the member's own profile; grants nothing


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=WorkspaceOut,
    responses={409: {"description": "The user already owns the maximum number of workspaces"}},
)
async def create_workspace(
    body: WorkspaceCreate, user: CurrentUser, db: DbSession, settings: AppSettings
) -> WorkspaceOut:
    # Two creates at the same moment can both pass; the overshoot is at most one workspace.
    await limits.check_workspace_quota(db, settings, user.id)
    organization = body.organization.strip() if body.organization is not None else None
    workspace = Workspace(
        name=body.name,
        created_by=user.id,
        organization=(organization if body.organization is not None else user.organization) or None,
    )
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER))
    await db.commit()
    await db.refresh(workspace)
    return _workspace_out(workspace, WorkspaceRole.OWNER)


@router.get("", response_model=list[WorkspaceOut])
async def list_workspaces(user: CurrentUser, db: DbSession) -> list[WorkspaceOut]:
    rows = await db.execute(
        select(Workspace, WorkspaceMember.role)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(WorkspaceMember.user_id == user.id, Workspace.deleted_at.is_(None))
        .order_by(Workspace.created_at, Workspace.id)
    )
    return [_workspace_out(ws, WorkspaceRole(role)) for ws, role in rows]


@router.get("/{workspace_id}", response_model=WorkspaceOut)
async def get_workspace(access: MemberAccess) -> WorkspaceOut:
    return _workspace_out(access.workspace, access.role)


@router.patch("/{workspace_id}", response_model=WorkspaceOut)
async def update_workspace(
    body: WorkspaceUpdate, access: MemberAccess, db: DbSession
) -> WorkspaceOut:
    """Rename the workspace or change its organization (owner or admin); whether members may
    use cloud models is the owner's decision."""
    access.require_admin()
    if body.allow_cloud_models is not None:
        access.require_owner()
    workspace = access.workspace
    if body.name is not None:
        workspace.name = body.name
    if body.organization is not None:
        workspace.organization = body.organization.strip() or None
    if body.allow_cloud_models is not None:
        workspace.allow_cloud_models = body.allow_cloud_models
    await db.commit()
    await db.refresh(workspace)
    return _workspace_out(workspace, access.role)


@router.delete(
    "/{workspace_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        403: {"description": "Only the owner can delete the workspace"},
        409: {"description": "A source of the workspace is syncing"},
    },
)
async def delete_workspace(
    access: MemberAccess, db: DbSession, storage: StorageDep, store: VectorStoreDep
) -> Response:
    """Delete the workspace for everyone, with all its documents, sources, conversations and
    invitation links (owner only). It disappears at once; its data is purged right after."""
    access.require_owner()
    workspace = access.workspace
    # A running sync would keep writing documents into the workspace being purged.
    syncing = await db.scalar(
        select(Source.id).where(
            Source.workspace_id == workspace.id,
            Source.status == SourceStatus.SYNCING,
            Source.sync_started_at > func.now() - text("interval '30 minutes'"),
        )
    )
    if syncing is not None:
        raise ConflictError("A source is syncing. Try again when the sync has finished.")
    workspace_id = workspace.id
    workspace.deleted_at = datetime.now(UTC)
    await db.commit()
    logger.info("workspace deleted", extra={"workspace_id": str(workspace_id)})
    try:
        await purge_workspace(db, storage, store, workspace_id)
    except Exception:
        # Already hidden and out of the quota; the background upkeep finishes the purge.
        await db.rollback()
        logger.exception("workspace purge deferred", extra={"workspace_id": str(workspace_id)})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _workspace_out(workspace: Workspace, role: WorkspaceRole) -> WorkspaceOut:
    return WorkspaceOut(
        id=workspace.id,
        name=workspace.name,
        role=role,
        created_at=workspace.created_at,
        organization=workspace.organization,
        allow_cloud_models=workspace.allow_cloud_models,
    )


@router.get("/{workspace_id}/members", response_model=list[MemberOut])
async def list_members(access: MemberAccess, db: DbSession) -> list[MemberOut]:
    rows = await db.execute(
        select(User, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == access.workspace.id)
        .order_by(WorkspaceMember.created_at, User.email)
    )
    return [_member_out(member_user, member) for member_user, member in rows]


@router.post(
    "/{workspace_id}/members", status_code=status.HTTP_201_CREATED, response_model=MemberOut
)
async def add_member(body: MemberAdd, access: MemberAccess, db: DbSession) -> MemberOut:
    """Add someone who has signed in once (owner or admin; only the owner makes admins)."""
    _require_may_assign(access, body.role)
    new_user = await db.scalar(select(User).where(User.email == body.email))
    if new_user is None:
        raise NotFoundError("No user with this email has signed in yet. Ask them to sign in once.")
    member = WorkspaceMember(workspace_id=access.workspace.id, user_id=new_user.id, role=body.role)
    db.add(member)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise ConflictError("This user is already a member of the workspace.") from exc
    await db.refresh(member)
    return _member_out(new_user, member)


@router.delete(
    "/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        403: {"description": "Only the owner or an admin can remove other members"},
        409: {"description": "The owner cannot leave their own workspace"},
    },
)
async def remove_member(user_id: uuid.UUID, access: MemberAccess, db: DbSession) -> Response:
    """The owner or an admin removes someone, or a member leaves (removes themselves).

    Admins remove members and viewers; only the owner removes an admin.

    Their conversations in this workspace are deleted with the membership (they were private
    to them). Documents and sources they added stay: they belong to the workspace."""
    if user_id != access.user.id:
        access.require_admin()
    elif access.is_owner:
        raise ConflictError(
            "The owner cannot leave the workspace. Hand it over to someone else, or delete it."
        )
    member = await db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == access.workspace.id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is None:
        raise NotFoundError("Member not found.")
    if member.role == WorkspaceRole.OWNER:
        raise ConflictError("The owner cannot be removed.")
    if user_id != access.user.id and member.role == WorkspaceRole.ADMIN and not access.is_owner:
        raise ForbiddenError("Only the owner can remove an admin.")
    await db.execute(
        delete(Conversation).where(
            Conversation.workspace_id == access.workspace.id, Conversation.user_id == user_id
        )
    )
    await db.delete(member)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{workspace_id}/members/{user_id}",
    response_model=MemberOut,
    responses={
        403: {"description": "Not allowed to give or change this role"},
        409: {"description": "The owner's role changes only by handing the workspace over"},
    },
)
async def change_member_role(
    user_id: uuid.UUID, body: MemberRoleUpdate, access: MemberAccess, db: DbSession
) -> MemberOut:
    """Change someone's role. The owner gives any role; an admin switches members and viewers.
    Nobody changes their own role (the owner hands the workspace over instead)."""
    _require_may_assign(access, body.role)
    if user_id == access.user.id:
        raise ConflictError("You cannot change your own role.")
    row = (
        await db.execute(
            select(User, WorkspaceMember)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(
                WorkspaceMember.workspace_id == access.workspace.id,
                WorkspaceMember.user_id == user_id,
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Member not found.")
    member_user, member = row
    if member.role == WorkspaceRole.OWNER:
        raise ConflictError("The owner's role changes only by handing the workspace over.")
    if member.role == WorkspaceRole.ADMIN and not access.is_owner:
        raise ForbiddenError("Only the owner can change an admin's role.")
    member.role = body.role
    await db.commit()
    await db.refresh(member)
    return _member_out(member_user, member)


@router.post(
    "/{workspace_id}/transfer",
    response_model=list[MemberOut],
    responses={
        403: {"description": "Only the owner can hand the workspace over"},
        404: {"description": "The new owner is not a member of the workspace"},
    },
)
async def transfer_ownership(
    body: OwnershipTransfer, access: MemberAccess, db: DbSession
) -> list[MemberOut]:
    """Hand the workspace over to another member (owner only). The new owner gets every right
    and the workspace counts in their quota; the previous owner stays on as an admin."""
    access.require_owner()
    if body.user_id == access.user.id:
        raise ConflictError("You already own this workspace.")
    target = await db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == access.workspace.id,
            WorkspaceMember.user_id == body.user_id,
        )
    )
    if target is None:
        raise NotFoundError("Member not found.")
    # Demote first: the database allows only one owner per workspace at any moment.
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == access.workspace.id,
            WorkspaceMember.user_id == access.user.id,
        )
        .values(role=WorkspaceRole.ADMIN)
    )
    await db.execute(
        update(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == access.workspace.id,
            WorkspaceMember.user_id == body.user_id,
        )
        .values(role=WorkspaceRole.OWNER)
    )
    await db.commit()
    logger.info("workspace ownership transferred", extra={"workspace_id": str(access.workspace.id)})
    return await list_members(access, db)


def _require_may_assign(access: WorkspaceAccess, role: WorkspaceRole) -> None:
    access.require_admin()
    if role == WorkspaceRole.ADMIN and not access.is_owner:
        raise ForbiddenError("Only the owner can make someone an admin.")


def _member_out(user: User, member: WorkspaceMember) -> MemberOut:
    return MemberOut(
        user_id=user.id,
        email=user.email,
        name=user.name,
        role=member.role,
        joined_at=member.created_at,
        organization=user.organization,
        job_title=user.job_title,
    )
