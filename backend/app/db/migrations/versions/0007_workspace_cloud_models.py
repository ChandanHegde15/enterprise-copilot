"""workspaces.allow_cloud_models (bring your own model)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-12

Members may answer with their own model from the browser. A local model keeps the passages on
their machine; a cloud model sends them to that provider, so the workspace owner decides
whether that is allowed. Off by default, also for existing workspaces.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "allow_cloud_models",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "allow_cloud_models")
