"""Invitation links (Module 12).

The owner creates a link; anyone signed in who opens it can join the workspace as a member.
Before, the owner could only add people who had already signed in, by email.

- The link holds a random 256-bit token. Only its SHA-256 hash is stored, and the token is
  shown once, when the link is created.
- The website puts the token after ``#`` (``/join#<token>``), and the API takes it in a POST
  body: browsers never send the part after ``#``, so the token stays out of server and proxy
  logs.
- A link works until it expires (1 to 30 days), until it has been used ``max_uses`` times,
  or until the owner deletes it. An unknown, expired, used-up or deleted link, or one whose
  workspace was deleted, all give the same 404.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.deps import AppSettings, CurrentUser, DbSession
from app.core.errors import ConflictError, NotFoundError
from app.models import User, Workspace, WorkspaceInvite, WorkspaceMember, WorkspaceRole
from app.workspaces.access import MemberAccess

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/invites", tags=["invites"])
join_router = APIRouter(prefix="/api/v1/invites", tags=["invites"])

TOKEN_BYTES = 32


def hash_invite_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# A link can make someone a member or a viewer; admins are chosen by name, never by link.
InviteRole = Literal[WorkspaceRole.MEMBER, WorkspaceRole.VIEWER]


class InviteCreate(BaseModel):
    expires_in_days: int = Field(default=7, ge=1, le=30)
    max_uses: int = Field(default=10, ge=1, le=100)
    role: InviteRole = WorkspaceRole.MEMBER


class InviteOut(BaseModel):
    id: uuid.UUID
    role: WorkspaceRole
    max_uses: int
    use_count: int
    expires_at: datetime
    created_at: datetime
    created_by: uuid.UUID | None


class InviteCreated(InviteOut):
    token: str = Field(description="Shown once. The link is <site>/join#<token>.")


class InviteToken(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class InvitePreview(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    invited_by: str | None
    role: WorkspaceRole
    already_member: bool
    expires_at: datetime


class JoinResult(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    joined: bool = Field(description="False if the user was already a member")


def _out(invite: WorkspaceInvite) -> InviteOut:
    return InviteOut(
        id=invite.id,
        role=invite.role,
        max_uses=invite.max_uses,
        use_count=invite.use_count,
        expires_at=invite.expires_at,
        created_at=invite.created_at,
        created_by=invite.created_by,
    )


def _usable():
    """Conditions of a link that still works."""
    return (
        WorkspaceInvite.expires_at > func.now(),
        WorkspaceInvite.use_count < WorkspaceInvite.max_uses,
        Workspace.deleted_at.is_(None),
    )


# ------------------------------------------------------ owner or admin: manage links


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=InviteCreated,
    responses={409: {"description": "The workspace has the maximum number of working links"}},
)
async def create_invite(
    body: InviteCreate, access: MemberAccess, db: DbSession, settings: AppSettings
) -> InviteCreated:
    access.require_admin()
    workspace_id = access.workspace.id
    # Used-up and expired links are no use to anyone: clear them out first.
    await db.execute(
        delete(WorkspaceInvite).where(
            WorkspaceInvite.workspace_id == workspace_id,
            (WorkspaceInvite.expires_at <= func.now())
            | (WorkspaceInvite.use_count >= WorkspaceInvite.max_uses),
        )
    )
    working = await db.scalar(
        select(func.count()).where(WorkspaceInvite.workspace_id == workspace_id)
    )
    limit = settings.max_invites_per_workspace
    if (working or 0) >= limit:
        raise ConflictError(
            f"A workspace can have up to {limit} working invitation links. Delete one first.",
            extra={"limit": "invites", "used": working, "max": limit},
        )
    token = secrets.token_urlsafe(TOKEN_BYTES)
    invite = WorkspaceInvite(
        workspace_id=workspace_id,
        created_by=access.user.id,
        token_hash=hash_invite_token(token),
        role=body.role,
        max_uses=body.max_uses,
        expires_at=datetime.now(UTC) + timedelta(days=body.expires_in_days),
    )
    db.add(invite)
    await db.commit()
    await db.refresh(invite)
    return InviteCreated(**_out(invite).model_dump(), token=token)


@router.get("", response_model=list[InviteOut])
async def list_invites(access: MemberAccess, db: DbSession) -> list[InviteOut]:
    """The links that still work (owner or admin). Tokens are never shown again."""
    access.require_admin()
    rows = await db.scalars(
        select(WorkspaceInvite)
        .join(Workspace, Workspace.id == WorkspaceInvite.workspace_id)
        .where(WorkspaceInvite.workspace_id == access.workspace.id, *_usable())
        .order_by(WorkspaceInvite.created_at.desc(), WorkspaceInvite.id)
    )
    return [_out(invite) for invite in rows]


@router.delete("/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_invite(invite_id: uuid.UUID, access: MemberAccess, db: DbSession) -> Response:
    """Turn a link off at once (owner or admin)."""
    access.require_admin()
    result = await db.execute(
        delete(WorkspaceInvite).where(
            WorkspaceInvite.id == invite_id, WorkspaceInvite.workspace_id == access.workspace.id
        )
    )
    await db.commit()
    if result.rowcount == 0:
        raise NotFoundError("Invitation link not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ anyone: join


async def _find(db: AsyncSession, token: str) -> tuple[WorkspaceInvite, Workspace]:
    row = (
        await db.execute(
            select(WorkspaceInvite, Workspace)
            .join(Workspace, Workspace.id == WorkspaceInvite.workspace_id)
            .where(WorkspaceInvite.token_hash == hash_invite_token(token), *_usable())
        )
    ).one_or_none()
    if row is None:
        raise _invalid()
    return row[0], row[1]


def _invalid() -> NotFoundError:
    return NotFoundError(
        "This invitation link does not work: it has expired, been used up or been turned off. "
        "Ask the workspace owner for a new one."
    )


async def _is_member(db: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    found = await db.scalar(
        select(WorkspaceMember.user_id).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id
        )
    )
    return found is not None


@join_router.post("/preview", response_model=InvitePreview)
async def preview_invite(body: InviteToken, user: CurrentUser, db: DbSession) -> InvitePreview:
    """What the link is for, before joining."""
    invite, workspace = await _find(db, body.token)
    inviter = (
        await db.scalar(select(User).where(User.id == invite.created_by))
        if invite.created_by
        else None
    )
    return InvitePreview(
        workspace_id=workspace.id,
        workspace_name=workspace.name,
        invited_by=(inviter.name or inviter.email) if inviter else None,
        role=invite.role,
        already_member=await _is_member(db, workspace.id, user.id),
        expires_at=invite.expires_at,
    )


@join_router.post("/accept", response_model=JoinResult)
async def accept_invite(body: InviteToken, user: CurrentUser, db: DbSession) -> JoinResult:
    """Join the workspace with the link's role (member or viewer). Opening it again is harmless."""
    invite, workspace = await _find(db, body.token)
    if await _is_member(db, workspace.id, user.id):
        return JoinResult(workspace_id=workspace.id, workspace_name=workspace.name, joined=False)
    # Count the use atomically: two people using the last use at the same moment cannot both
    # get in.
    used = await db.execute(
        update(WorkspaceInvite)
        .where(
            WorkspaceInvite.id == invite.id,
            WorkspaceInvite.use_count < WorkspaceInvite.max_uses,
            WorkspaceInvite.expires_at > func.now(),
        )
        .values(use_count=WorkspaceInvite.use_count + 1)
    )
    if used.rowcount == 0:
        await db.rollback()
        raise _invalid()
    added = await db.execute(
        insert(WorkspaceMember)
        .values(workspace_id=workspace.id, user_id=user.id, role=invite.role)
        .on_conflict_do_nothing()
    )
    if added.rowcount == 0:  # joined meanwhile in another tab: do not spend a use
        await db.rollback()
        return JoinResult(workspace_id=workspace.id, workspace_name=workspace.name, joined=False)
    await db.commit()
    return JoinResult(workspace_id=workspace.id, workspace_name=workspace.name, joined=True)
