"""Database integration tests: migrations, schema/model agreement, tenancy constraints."""

from __future__ import annotations

import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.db.base import Base
from app.main import create_app
from app.models import User, Workspace, WorkspaceMember, WorkspaceRole
from tests.conftest import make_settings

pytestmark = pytest.mark.integration


def _user(suffix: str | None = None) -> User:
    suffix = suffix or uuid.uuid4().hex[:8]
    return User(google_sub=f"sub-{suffix}", email=f"user-{suffix}@example.com", name="Test User")


async def test_migrations_create_expected_tables(db_engine: AsyncEngine) -> None:
    async with db_engine.connect() as conn:
        tables = await conn.run_sync(lambda sync_conn: set(inspect(sync_conn).get_table_names()))
    expected = {
        "users",
        "workspaces",
        "workspace_members",
        "auth_sessions",
        "documents",
        "chunks",
        "alembic_version",
    }
    assert expected <= tables


async def test_models_match_migrations(db_engine: AsyncEngine) -> None:
    """Fails if someone changes a model without writing a migration (or vice versa)."""

    def diff(sync_conn: object) -> list[object]:
        context = MigrationContext.configure(sync_conn, opts={"compare_type": True})  # type: ignore[arg-type]
        return compare_metadata(context, Base.metadata)

    async with db_engine.connect() as conn:
        differences = await conn.run_sync(diff)
    assert differences == []


def test_migrations_downgrade_and_upgrade_again(
    migrated_database: str, alembic_config: Config
) -> None:
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")


def test_ready_reports_database_and_qdrant_ok(migrated_database: str, qdrant_url: str) -> None:
    settings = make_settings(database_url=migrated_database, qdrant_url=qdrant_url)
    with TestClient(create_app(settings)) as client:
        response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok", "qdrant": "ok"}}


async def test_user_workspace_membership_roundtrip(db_session: AsyncSession) -> None:
    user = _user()
    workspace = Workspace(name="Platform Team", created_by=None)
    db_session.add_all([user, workspace])
    await db_session.flush()
    db_session.add(
        WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
    )
    await db_session.flush()

    member = await db_session.scalar(
        select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id)
    )
    assert member is not None
    assert member.role is WorkspaceRole.OWNER
    assert workspace.created_at is not None


async def test_only_one_owner_per_workspace(db_session: AsyncSession) -> None:
    first, second = _user(), _user()
    workspace = Workspace(name="Data Team")
    db_session.add_all([first, second, workspace])
    await db_session.flush()
    db_session.add(
        WorkspaceMember(workspace_id=workspace.id, user_id=first.id, role=WorkspaceRole.OWNER)
    )
    await db_session.flush()

    db_session.add(
        WorkspaceMember(workspace_id=workspace.id, user_id=second.id, role=WorkspaceRole.OWNER)
    )
    with pytest.raises(IntegrityError, match="uq_workspace_members_one_owner"):
        await db_session.flush()


async def test_email_must_be_lowercase(db_session: AsyncSession) -> None:
    db_session.add(User(google_sub="sub-upper", email="Someone@Example.com"))
    with pytest.raises(IntegrityError, match="email_lowercase"):
        await db_session.flush()


async def test_unknown_role_rejected(db_session: AsyncSession) -> None:
    user, workspace = _user(), Workspace(name="Ops")
    db_session.add_all([user, workspace])
    await db_session.flush()
    with pytest.raises(IntegrityError):
        await db_session.execute(
            WorkspaceMember.__table__.insert().values(
                workspace_id=workspace.id, user_id=user.id, role="superuser"
            )
        )


async def test_deleting_workspace_removes_memberships(db_session: AsyncSession) -> None:
    user, workspace = _user(), Workspace(name="Temp")
    db_session.add_all([user, workspace])
    await db_session.flush()
    db_session.add(
        WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
    )
    await db_session.flush()

    await db_session.delete(workspace)
    await db_session.flush()
    db_session.expunge_all()
    remaining = await db_session.scalar(
        select(WorkspaceMember).where(WorkspaceMember.user_id == user.id)
    )
    assert remaining is None


async def test_deleting_user_keeps_workspace_but_clears_creator(db_session: AsyncSession) -> None:
    creator = _user()
    db_session.add(creator)
    await db_session.flush()
    workspace = Workspace(name="Shared", created_by=creator.id)
    db_session.add(workspace)
    await db_session.flush()

    await db_session.delete(creator)
    await db_session.flush()
    db_session.expunge_all()
    reloaded = await db_session.get(Workspace, workspace.id)
    assert reloaded is not None
    assert reloaded.created_by is None
