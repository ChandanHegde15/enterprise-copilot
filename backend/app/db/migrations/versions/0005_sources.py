"""sources (GitHub repositories) and synced documents

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04

Documents gain ``source_id``/``source_path``/``blob_sha``. Upload duplicate detection
(``workspace_id, sha256``) becomes a partial unique index that skips synced files, because a
repository may hold identical files at different paths.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("repo_owner", sa.String(length=100), nullable=False),
        sa.Column("repo_name", sa.String(length=100), nullable=False),
        sa.Column("ref", sa.String(length=255), nullable=False),
        sa.Column("include_globs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "syncing",
                "synced",
                "failed",
                name="source_status",
                native_enum=False,
                create_constraint=True,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.Column("last_commit_sha", sa.String(length=40), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sync_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("file_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_sync", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("file_count >= 0", name=op.f("ck_sources_file_count_non_negative")),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_sources_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_sources_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sources")),
        sa.UniqueConstraint("id", "workspace_id", name=op.f("uq_sources_id_workspace_id")),
        sa.UniqueConstraint(
            "workspace_id",
            "repo_owner",
            "repo_name",
            name=op.f("uq_sources_workspace_id_repo_owner_repo_name"),
        ),
    )

    op.add_column("documents", sa.Column("source_id", sa.Uuid(), nullable=True))
    op.add_column("documents", sa.Column("source_path", sa.String(length=1024), nullable=True))
    op.add_column("documents", sa.Column("blob_sha", sa.String(length=40), nullable=True))
    # A synced document always belongs to a source in its own workspace.
    op.create_foreign_key(
        op.f("fk_documents_source_id_sources"),
        "documents",
        "sources",
        ["source_id", "workspace_id"],
        ["id", "workspace_id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        op.f("uq_documents_source_id_source_path"), "documents", ["source_id", "source_path"]
    )
    op.create_check_constraint(
        op.f("ck_documents_source_fields_together"),
        "documents",
        "(source_id IS NULL) = (source_path IS NULL) AND (source_id IS NULL) = (blob_sha IS NULL)",
    )
    # Duplicate detection applies to uploads only.
    op.drop_constraint(op.f("uq_documents_workspace_id_sha256"), "documents", type_="unique")
    op.create_index(
        "uq_documents_upload_sha256",
        "documents",
        ["workspace_id", "sha256"],
        unique=True,
        postgresql_where=sa.text("source_id IS NULL"),
    )


def downgrade() -> None:
    # Synced documents would break the restored upload-only rule; remove them first
    # (their vectors and files become orphans the application ignores).
    op.execute("DELETE FROM documents WHERE source_id IS NOT NULL")
    op.drop_index("uq_documents_upload_sha256", table_name="documents")
    op.create_unique_constraint(
        op.f("uq_documents_workspace_id_sha256"), "documents", ["workspace_id", "sha256"]
    )
    op.drop_constraint(op.f("ck_documents_source_fields_together"), "documents", type_="check")
    op.drop_constraint(op.f("uq_documents_source_id_source_path"), "documents", type_="unique")
    op.drop_constraint(op.f("fk_documents_source_id_sources"), "documents", type_="foreignkey")
    op.drop_column("documents", "blob_sha")
    op.drop_column("documents", "source_path")
    op.drop_column("documents", "source_id")
    op.drop_table("sources")
