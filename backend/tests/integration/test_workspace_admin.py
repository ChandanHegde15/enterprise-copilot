"""Module 12: deleting workspaces, leaving or removing members, invitation links, and
automatic GitHub sync.

PostgreSQL + Qdrant with the fake embedder and an in-memory fake GitHub repository.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.invites import hash_invite_token
from app.main import create_app
from app.maintenance import PassResult
from app.models import Conversation, Document, Source, Workspace, WorkspaceInvite
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeGitHub
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, stored_files, upload
from tests.integration.test_search import search
from tests.integration.test_sources import COMMIT_1_FILES, add_source, source_documents, sources_url

pytestmark = pytest.mark.integration

NEW_PAGE = b"# Retries\n\nTransports can retry failed connections with the quokka option.\n"


@pytest.fixture
def github() -> FakeGitHub:
    repo = FakeGitHub()
    repo.commit(COMMIT_1_FILES)
    return repo


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
def api(
    migrated_database: str, qdrant_url: str, storage_dir: Path, github: FakeGitHub
) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(storage_dir),
        sync_cooldown_minutes=0,
        auto_sync_interval_hours=24,
        max_invites_per_workspace=3,
    )
    app = create_app(settings, embedder=FakeEmbedder(), github=github)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def ws_url(workspace_id: str, suffix: str = "") -> str:
    return f"/api/v1/workspaces/{workspace_id}{suffix}"


def run_upkeep(api: TestClient, now: datetime | None = None) -> PassResult:
    """One background upkeep pass (the loop itself is off in tests)."""
    return api.portal.call(api.app.state.maintenance.run_once, now)  # type: ignore[union-attr]


def make_invite(api: TestClient, owner: dict[str, str], ws: str, **body: object) -> dict:
    response = api.post(ws_url(ws, "/invites"), json=body, headers=owner)
    assert response.status_code == 201, response.text
    return response.json()


def accept(api: TestClient, headers: dict[str, str], token: str):
    return api.post("/api/v1/invites/accept", json={"token": token}, headers=headers)


# ------------------------------------------------------------------ deleting a workspace


async def test_owner_deletes_a_workspace_and_everything_in_it_is_gone(
    api: TestClient, storage_dir: Path, db_engine: AsyncEngine
) -> None:
    owner = login(api)
    ws = create_workspace(api, owner, "Doomed")
    member = add_member(api, owner, ws)
    upload(api, owner, ws, "notes.md", b"# Notes\n\nThe wombat protocol needs two keys.\n")
    add_source(api, owner, ws)
    assert search(api, owner, ws, "wombat protocol")
    make_invite(api, owner, ws)
    api.post(ws_url(ws, "/conversations"), json={}, headers=member)
    assert stored_files(storage_dir)
    keep = create_workspace(api, owner, "Kept")
    upload(api, owner, keep, "kept.md", b"# Kept\n\nThe kept workspace mentions wombat too.\n")

    assert api.delete(ws_url(ws), headers=owner).status_code == 204

    for headers in (owner, member):
        assert api.get(ws_url(ws), headers=headers).status_code == 404
        assert ws not in [w["id"] for w in api.get("/api/v1/workspaces", headers=headers).json()]
    async with db_engine.connect() as conn:
        for model in (Workspace, Document, Source, Conversation, WorkspaceInvite):
            column = model.id if model is Workspace else model.workspace_id
            count = await conn.scalar(select(func.count()).where(column == uuid.UUID(ws)))
            assert count == 0, model.__tablename__
    assert await_count(api, ws) == 0
    # Only the other workspace's file is left, and its search still works.
    assert len(stored_files(storage_dir)) == 1
    assert search(api, owner, keep, "wombat")


def await_count(api: TestClient, ws: str) -> int:
    store = api.app.state.vector_store  # type: ignore[union-attr]
    return api.portal.call(store.count_workspace, uuid.UUID(ws))  # type: ignore[union-attr]


def test_deleting_frees_the_workspace_quota(api: TestClient) -> None:
    owner = login(api)
    made = [create_workspace(api, owner, f"W{i}") for i in range(3)]
    response = api.post("/api/v1/workspaces", json={"name": "Fourth"}, headers=owner)
    assert response.status_code == 409
    assert "Delete one" in response.json()["detail"]
    assert api.delete(ws_url(made[0]), headers=owner).status_code == 204
    assert api.post("/api/v1/workspaces", json={"name": "Fourth"}, headers=owner).status_code == 201


def test_only_the_owner_can_delete_and_outsiders_get_404(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    member = add_member(api, owner, ws)
    outsider = login(api)
    assert api.delete(ws_url(ws), headers=member).status_code == 403
    assert api.delete(ws_url(ws), headers=outsider).status_code == 404
    assert api.get(ws_url(ws), headers=owner).status_code == 200


def test_delete_is_refused_while_a_source_syncs(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    source = add_source(api, owner, ws)
    api.portal.call(_mark_syncing, api, source["id"])  # type: ignore[union-attr]
    response = api.delete(ws_url(ws), headers=owner)
    assert response.status_code == 409
    assert "syncing" in response.json()["detail"]


async def _mark_syncing(api: TestClient, source_id: str) -> None:
    async with api.app.state.session_factory() as db:  # type: ignore[union-attr]
        await db.execute(
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(status="syncing", sync_started_at=datetime.now(UTC))
        )
        await db.commit()


async def test_a_purge_that_failed_is_finished_by_the_upkeep(
    api: TestClient, storage_dir: Path, db_engine: AsyncEngine
) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    upload(api, owner, ws, "a.md", b"# A\n\nThe platypus rule applies on Fridays.\n")
    store = api.app.state.vector_store  # type: ignore[union-attr]
    real = store.delete_workspace

    async def down(workspace_id: uuid.UUID) -> None:
        raise RuntimeError("vector store down")

    store.delete_workspace = down
    try:
        assert api.delete(ws_url(ws), headers=owner).status_code == 204
    finally:
        store.delete_workspace = real
    # Hidden at once, but the row is still there (marked deleted) until the purge succeeds.
    assert api.get(ws_url(ws), headers=owner).status_code == 404
    async with db_engine.connect() as conn:
        assert await conn.scalar(
            text("SELECT deleted_at IS NOT NULL FROM workspaces WHERE id = :id"), {"id": ws}
        )
    result = run_upkeep(api)
    assert uuid.UUID(ws) in result.purged
    async with db_engine.connect() as conn:
        assert (
            await conn.scalar(text("SELECT count(*) FROM workspaces WHERE id = :id"), {"id": ws})
            == 0
        )
    assert await_count(api, ws) == 0
    assert stored_files(storage_dir) == []


# ------------------------------------------------------------------ members leave / removed


async def test_owner_removes_a_member_and_their_conversations_go(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    member = add_member(api, owner, ws)
    api.post(ws_url(ws, "/conversations"), json={}, headers=member)
    member_id = api.get("/api/v1/auth/me", headers=member).json()["id"]

    assert api.delete(ws_url(ws, f"/members/{member_id}"), headers=owner).status_code == 204
    assert api.get(ws_url(ws), headers=member).status_code == 404
    async with db_engine.connect() as conn:
        left = await conn.scalar(
            select(func.count()).where(
                Conversation.workspace_id == uuid.UUID(ws),
                Conversation.user_id == uuid.UUID(member_id),
            )
        )
    assert left == 0
    assert api.delete(ws_url(ws, f"/members/{member_id}"), headers=owner).status_code == 404


def test_a_member_can_leave_but_not_remove_others_and_the_owner_cannot_leave(
    api: TestClient,
) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    first = add_member(api, owner, ws)
    second = add_member(api, owner, ws)
    me = lambda h: api.get("/api/v1/auth/me", headers=h).json()["id"]  # noqa: E731
    assert api.delete(ws_url(ws, f"/members/{me(second)}"), headers=first).status_code == 403
    assert api.delete(ws_url(ws, f"/members/{me(owner)}"), headers=first).status_code == 403
    assert api.delete(ws_url(ws, f"/members/{me(owner)}"), headers=owner).status_code == 409
    assert api.delete(ws_url(ws, f"/members/{me(first)}"), headers=first).status_code == 204
    assert api.get(ws_url(ws), headers=first).status_code == 404
    assert api.get(ws_url(ws), headers=second).status_code == 200


# ------------------------------------------------------------------------ invitation links


async def test_invite_link_lets_someone_join_and_only_its_hash_is_stored(
    api: TestClient, db_engine: AsyncEngine
) -> None:
    owner = login(api, name="Owner")
    ws = create_workspace(api, owner, "Handbook team")
    invite = make_invite(api, owner, ws, expires_in_days=3, max_uses=2)
    token = invite["token"]
    assert len(token) >= 40
    async with db_engine.connect() as conn:
        stored = await conn.scalar(
            select(WorkspaceInvite.token_hash).where(WorkspaceInvite.id == uuid.UUID(invite["id"]))
        )
    assert stored == hash_invite_token(token) and token not in stored

    newcomer = login(api, unique_email("new"))
    preview = api.post("/api/v1/invites/preview", json={"token": token}, headers=newcomer)
    assert preview.status_code == 200, preview.text
    assert preview.json()["workspace_name"] == "Handbook team"
    assert preview.json()["already_member"] is False

    joined = accept(api, newcomer, token)
    assert joined.status_code == 200 and joined.json()["joined"] is True
    assert api.get(ws_url(ws), headers=newcomer).json()["role"] == "member"
    # Opening it again is harmless and does not spend a use.
    again = accept(api, newcomer, token)
    assert again.status_code == 200 and again.json()["joined"] is False
    listed = api.get(ws_url(ws, "/invites"), headers=owner).json()
    assert [i["use_count"] for i in listed] == [1]
    assert "token" not in listed[0]


def test_a_used_up_expired_or_deleted_link_stops_working(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    one_use = make_invite(api, owner, ws, max_uses=1)["token"]
    assert accept(api, login(api), one_use).status_code == 200
    late = login(api)
    assert accept(api, late, one_use).status_code == 404
    assert (
        api.post("/api/v1/invites/preview", json={"token": one_use}, headers=late).status_code
        == 404
    )

    turned_off = make_invite(api, owner, ws)
    assert api.delete(ws_url(ws, f"/invites/{turned_off['id']}"), headers=owner).status_code == 204
    assert accept(api, late, turned_off["token"]).status_code == 404

    expired = make_invite(api, owner, ws)
    api.portal.call(_expire, api, expired["id"])  # type: ignore[union-attr]
    assert accept(api, late, expired["token"]).status_code == 404
    assert accept(api, late, "not-a-real-token-at-all").status_code == 404
    assert api.get(ws_url(ws), headers=late).status_code == 404


async def _expire(api: TestClient, invite_id: str) -> None:
    async with api.app.state.session_factory() as db:  # type: ignore[union-attr]
        await db.execute(
            update(WorkspaceInvite)
            .where(WorkspaceInvite.id == uuid.UUID(invite_id))
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
        await db.commit()


def test_a_link_to_a_deleted_workspace_does_not_work(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    token = make_invite(api, owner, ws)["token"]
    assert api.delete(ws_url(ws), headers=owner).status_code == 204
    assert accept(api, login(api), token).status_code == 404


def test_only_the_owner_manages_links_and_their_number_is_limited(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    member = add_member(api, owner, ws)
    outsider = login(api)
    assert api.post(ws_url(ws, "/invites"), json={}, headers=member).status_code == 403
    assert api.get(ws_url(ws, "/invites"), headers=member).status_code == 403
    assert api.post(ws_url(ws, "/invites"), json={}, headers=outsider).status_code == 404
    links = [make_invite(api, owner, ws) for _ in range(3)]
    response = api.post(ws_url(ws, "/invites"), json={}, headers=owner)
    assert response.status_code == 409
    assert api.delete(ws_url(ws, f"/invites/{links[0]['id']}"), headers=member).status_code == 403
    # Another workspace's owner cannot delete this workspace's link through their own.
    other = create_workspace(api, outsider)
    assert (
        api.delete(ws_url(other, f"/invites/{links[0]['id']}"), headers=outsider).status_code == 404
    )
    assert len(api.get(ws_url(ws, "/invites"), headers=owner).json()) == 3
    for body in ({"max_uses": 0}, {"expires_in_days": 31}):
        assert api.post(ws_url(ws, "/invites"), json=body, headers=owner).status_code == 422


def test_invite_routes_need_a_login(api: TestClient) -> None:
    assert api.post("/api/v1/invites/accept", json={"token": "x" * 20}).status_code == 401
    assert api.post("/api/v1/invites/preview", json={"token": "x" * 20}).status_code == 401


# --------------------------------------------------------------------------- auto sync


def test_auto_sync_runs_when_due_and_picks_up_new_commits(
    api: TestClient, github: FakeGitHub
) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    source = add_source(api, owner, ws)
    assert source["auto_sync"] is False and source["next_auto_sync_at"] is None

    response = api.patch(
        sources_url(ws, f"/{source['id']}"), json={"auto_sync": True}, headers=owner
    )
    assert response.status_code == 200, response.text
    due = datetime.fromisoformat(response.json()["next_auto_sync_at"])
    started = datetime.fromisoformat(source["last_synced_at"])
    assert timedelta(hours=23) < due - started < timedelta(hours=25)

    github.commit({**COMMIT_1_FILES, "docs/retries.md": NEW_PAGE})
    # Not due yet: nothing happens.
    assert uuid.UUID(source["id"]) not in run_upkeep(api).synced
    assert "docs/retries.md" not in source_documents(api, owner, ws, source["id"])
    # A day later the upkeep syncs it.
    result = run_upkeep(api, datetime.now(UTC) + timedelta(hours=25))
    assert uuid.UUID(source["id"]) in result.synced
    assert "docs/retries.md" in source_documents(api, owner, ws, source["id"])


def test_auto_sync_skips_sources_with_it_off_and_deleted_workspaces(api: TestClient) -> None:
    owner = login(api)
    off_ws = create_workspace(api, owner, "Off")
    off = add_source(api, owner, off_ws)
    gone_ws = create_workspace(api, owner, "Gone")
    gone = add_source(api, owner, gone_ws)
    api.patch(sources_url(gone_ws, f"/{gone['id']}"), json={"auto_sync": True}, headers=owner)
    api.portal.call(_soft_delete, api, gone_ws)  # type: ignore[union-attr]
    later = datetime.now(UTC) + timedelta(days=3)
    synced = run_upkeep(api, later).synced
    assert uuid.UUID(off["id"]) not in synced
    assert uuid.UUID(gone["id"]) not in synced


async def _soft_delete(api: TestClient, ws: str) -> None:
    """Marked deleted but not purged (as if the purge had failed); the upkeep will purge it."""
    async with api.app.state.session_factory() as db:  # type: ignore[union-attr]
        await db.execute(
            update(Workspace).where(Workspace.id == uuid.UUID(ws)).values(deleted_at=func.now())
        )
        await db.commit()


def test_only_a_manager_can_switch_auto_sync(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    member = add_member(api, owner, ws)
    source = add_source(api, owner, ws)
    url = sources_url(ws, f"/{source['id']}")
    assert api.patch(url, json={"auto_sync": True}, headers=member).status_code == 403
    assert api.patch(url, json={"auto_sync": True}, headers=login(api)).status_code == 404
    assert api.patch(url, json={"auto_sync": True}, headers=owner).json()["auto_sync"] is True
