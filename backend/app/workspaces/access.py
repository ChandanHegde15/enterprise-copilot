"""Workspace access control (requirement R3).

Every workspace-scoped endpoint resolves the workspace through ``require_member``. A workspace
the user does not belong to (or that does not exist, or is deleted) gives the same 404, so
outsiders cannot even learn that it exists. Inside a workspace the role decides what a member
may do (see ``WorkspaceRole``): owner > admin > member > viewer.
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

# Higher number, more rights.
RANK = {
    WorkspaceRole.VIEWER: 0,
    WorkspaceRole.MEMBER: 1,
    WorkspaceRole.ADMIN: 2,
    WorkspaceRole.OWNER: 3,
}


@dataclass(frozen=True)
class WorkspaceAccess:
    workspace: Workspace
    user: User
    role: WorkspaceRole

    @property
    def is_owner(self) -> bool:
        return self.role is WorkspaceRole.OWNER

    @property
    def is_admin(self) -> bool:
        """Owner or admin: manages members, links, and every source and document."""
        return RANK[self.role] >= RANK[WorkspaceRole.ADMIN]

    @property
    def can_contribute(self) -> bool:
        """Everyone but viewers may upload documents and add or sync sources."""
        return self.role is not WorkspaceRole.VIEWER

    def require_owner(self) -> None:
        if not self.is_owner:
            raise ForbiddenError("Only the workspace owner can do this.")

    def require_admin(self) -> None:
        if not self.is_admin:
            raise ForbiddenError("Only the workspace owner or an admin can do this.")

    def require_contributor(self) -> None:
        if not self.can_contribute:
            raise ForbiddenError("Viewers can read and ask, but not add or change content.")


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
