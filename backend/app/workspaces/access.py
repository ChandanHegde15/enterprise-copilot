"""Workspace access control (requirement R3).

Every workspace-scoped endpoint resolves the workspace through ``require_member``. A workspace
the user does not belong to (or that does not exist, or is deleted) gives the same 404, so
outsiders cannot even learn that it exists.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from sqlalchemy import select

from app.auth.deps import CurrentUser, DbSession
from app.core.errors import ForbiddenError, NotFoundError
from app.models import User, Workspace, WorkspaceMember, WorkspaceRole


@dataclass(frozen=True)
class WorkspaceAccess:
    workspace: Workspace
    user: User
    role: WorkspaceRole

    @property
    def is_owner(self) -> bool:
        return self.role is WorkspaceRole.OWNER

    def require_owner(self) -> None:
        if not self.is_owner:
            raise ForbiddenError("Only the workspace owner can do this.")


async def require_member(
    workspace_id: uuid.UUID, user: CurrentUser, db: DbSession
) -> WorkspaceAccess:
    row = (
        await db.execute(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                Workspace.id == workspace_id,
                Workspace.deleted_at.is_(None),
                WorkspaceMember.user_id == user.id,
            )
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError("Workspace not found.")
    workspace, role = row
    return WorkspaceAccess(workspace=workspace, user=user, role=WorkspaceRole(role))


MemberAccess = Annotated[WorkspaceAccess, Depends(require_member)]
