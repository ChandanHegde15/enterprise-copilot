"""users.organization and workspaces.organization (profiles)

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-12

A person's profile has their organization; a workspace records the organization it belongs to.
Both are free text and optional, so existing rows need no value.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("organization", sa.String(length=120), nullable=True))
    op.add_column("workspaces", sa.Column("organization", sa.String(length=120), nullable=True))


def downgrade() -> None:
    op.drop_column("workspaces", "organization")
    op.drop_column("users", "organization")
