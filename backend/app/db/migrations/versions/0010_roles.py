"""Admin and viewer roles, invitation link roles, job titles

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-12

workspace_members.role was owner/member; it gains admin and viewer (a VARCHAR with a CHECK
constraint, so only the constraint changes). Invitation links record the role they give
(member or viewer). users.job_title is free text shown to others; it grants nothing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLES = "'owner', 'admin', 'member', 'viewer'"


def upgrade() -> None:
    op.drop_constraint("workspace_role", "workspace_members", type_="check")
    op.create_check_constraint("workspace_role", "workspace_members", f"role IN ({ROLES})")
    op.add_column(
        "workspace_invites",
        sa.Column("role", sa.String(length=16), server_default=sa.text("'member'"), nullable=False),
    )
    op.create_check_constraint("workspace_role", "workspace_invites", f"role IN ({ROLES})")
    op.add_column("users", sa.Column("job_title", sa.String(length=80), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "job_title")
    op.drop_constraint("workspace_role", "workspace_invites", type_="check")
    op.drop_column("workspace_invites", "role")
    op.execute("UPDATE workspace_members SET role = 'member' WHERE role IN ('admin', 'viewer')")
    op.drop_constraint("workspace_role", "workspace_members", type_="check")
    op.create_check_constraint("workspace_role", "workspace_members", "role IN ('owner', 'member')")
