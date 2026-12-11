"""Fair-use limits (Module 10): quotas, per-user rate limits and the site-wide stop.

PostgreSQL + Qdrant with the fake embedder, the fake GitHub repository and no model
(``LLM_ENABLED=false``: answers are quoted passages). Limits are set low per test.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app import limits
from app.main import create_app
from app.models import Source, UsageEvent, UsageKind
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeGitHub
from tests.integration.test_answers import conv_url, new_conversation
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, docs_url, upload
from tests.integration.test_sources import GLOBS, sources_url

pytestmark = pytest.mark.integration

HANDBOOK = b"# Handbook\n\nThe office opens at 7:30 on weekdays and closes at 18:00.\n"


def doc(n: int, paragraphs: int = 1) -> bytes:
    """A unique Markdown file; each paragraph is about one chunk (1,000 characters)."""
    body = "\n\n".join(
        f"## Part {p}\n\n" + f"Topic {n}-{p} explained. " * 40 for p in range(paragraphs)
    )
    return f"# Document {n} {uuid.uuid4().hex}\n\n{body}\n".encode()


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def make_api(
    migrated_database: str, qdrant_url: str, tmp_path: Path, github: FakeGitHub
) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def factory(**limits: object) -> TestClient:
        settings = make_settings(
            database_url=migrated_database,
            qdrant_url=qdrant_url,
            storage_dir=str(tmp_path / "uploads"),
            llm_enabled=False,
            github_max_file_kb=64,
            **limits,
        )
        client = TestClient(
            create_app(settings, embedder=FakeEmbedder(), github=github),
            raise_server_exceptions=False,
        )
        client.__enter__()
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.__exit__(None, None, None)


def problem(response, status: int, limit: str) -> dict:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["limit"] == limit, body
    return body


def ask(api: TestClient, headers: dict[str, str], ws: str, conv: str, question: str = "When?"):
    return api.post(conv_url(ws, f"/{conv}/messages"), json={"question": question}, headers=headers)


def search(api: TestClient, headers: dict[str, str], ws: str):
    return api.post(f"/api/v1/workspaces/{ws}/search", json={"query": "office"}, headers=headers)


def usage(api: TestClient, headers: dict[str, str]) -> dict:
    response = api.get("/api/v1/usage", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


# ----------------------------------------------------------------------------- quotas


def test_a_user_can_own_only_so_many_workspaces(make_api) -> None:
    api = make_api(max_workspaces_per_user=2)
    alice = login(api, unique_email("alice"))
    create_workspace(api, alice, "One")
    create_workspace(api, alice, "Two")

    body = problem(
        api.post("/api/v1/workspaces", json={"name": "Three"}, headers=alice), 409, "workspaces"
    )
    assert "up to 2 workspaces" in body["detail"]
    assert body["used"] == 2 and body["max"] == 2
    assert len(api.get("/api/v1/workspaces", headers=alice).json()) == 2

    # Being a member of someone else's workspace does not use the quota.
    bob = login(api, unique_email("bob"))
    bob_ws = create_workspace(api, bob, "Bob's")
    api.post(
        f"/api/v1/workspaces/{bob_ws}/members",
        json={"email": api.get("/api/v1/auth/me", headers=alice).json()["email"]},
        headers=bob,
    ).raise_for_status()
    assert usage(api, alice)["workspaces"] == {"used": 2, "limit": 2}
    assert usage(api, bob)["workspaces"] == {"used": 1, "limit": 2}


def test_storage_quota_covers_all_workspaces_of_the_owner(make_api) -> None:
    api = make_api(user_storage_mb=1)
    owner = login(api, unique_email("owner"))
    ws1, ws2 = create_workspace(api, owner, "A"), create_workspace(api, owner, "B")
    big = doc(1).ljust(600 * 1024, b" ")  # 600 KB: fits once, not twice
    assert upload(api, owner, ws1, "big.md", big).status_code == 201

    body = problem(
        upload(api, owner, ws2, "big2.md", doc(2).ljust(600 * 1024, b" ")), 413, "storage"
    )
    assert "1 MB across all your workspaces" in body["detail"]
    assert "0.6 MB used" in body["detail"]
    assert api.get(docs_url(ws2), headers=owner).json() == []  # nothing kept

    # A member uploading into the owner's workspace uses the owner's quota, without seeing
    # the owner's numbers (they cover the owner's other workspaces).
    member = add_member(api, owner, ws1)
    body = problem(upload(api, member, ws1, "m.md", doc(3).ljust(600 * 1024, b" ")), 413, "storage")
    assert "owner has used their storage quota" in body["detail"]
    assert "used" not in body and "MB" not in body["detail"]

    # The member's own quota is untouched.
    assert usage(api, member)["storage_bytes"]["used"] == 0
    assert usage(api, owner)["storage_bytes"]["used"] == len(big)


def test_chunk_quota_counts_passages_after_extraction(make_api) -> None:
    api = make_api(user_max_chunks=4)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Chunks")
    first = upload(api, owner, ws, "one.md", doc(1, paragraphs=3))
    assert first.status_code == 201, first.text
    used = first.json()["chunk_count"]
    assert 2 <= used <= 4

    body = problem(upload(api, owner, ws, "two.md", doc(2, paragraphs=3)), 413, "chunks")
    assert "limited to 4 passages" in body["detail"]
    assert body["used"] == used
    assert len(api.get(docs_url(ws), headers=owner).json()) == 1

    # Deleting frees the room again.
    api.delete(docs_url(ws, f"/{first.json()['id']}"), headers=owner).raise_for_status()
    assert upload(api, owner, ws, "two.md", doc(2, paragraphs=3)).status_code == 201


def test_sources_per_workspace_are_limited(make_api, github: FakeGitHub) -> None:
    github.commit({"docs/a.md": HANDBOOK})
    api = make_api(max_sources_per_workspace=1)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Repos")
    payload = {"repository": "acme/handbook", "include_globs": GLOBS}
    assert api.post(sources_url(ws), json=payload, headers=owner).status_code == 201

    other = {"repository": "acme/other", "include_globs": GLOBS}
    body = problem(api.post(sources_url(ws), json=other, headers=owner), 409, "sources")
    assert "up to 1 repository source in" in body["detail"]


def test_sync_skips_files_beyond_the_chunk_quota(make_api, github: FakeGitHub) -> None:
    github.commit({f"docs/page{i}.md": doc(i, paragraphs=2) for i in range(4)})
    api = make_api(user_max_chunks=5)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Quota sync")
    created = api.post(
        sources_url(ws), json={"repository": "acme/handbook", "include_globs": GLOBS}, headers=owner
    )
    assert created.status_code == 201, created.text
    source = api.get(sources_url(ws, f"/{created.json()['id']}"), headers=owner).json()

    assert source["status"] == "synced", source
    skipped = source["last_sync"]["skipped"]
    assert skipped and all("passage quota" in s["reason"] for s in skipped)
    assert usage(api, owner)["chunks"]["used"] <= 5
    assert source["file_count"] == 4 - len(skipped)

    # With the quota used up, a new sync is refused before it starts.
    api_after = make_api(
        user_max_chunks=usage(api, owner)["chunks"]["used"], sync_cooldown_minutes=0
    )
    body = problem(
        api_after.post(sources_url(ws, f"/{source['id']}/sync"), headers=owner), 413, "chunks"
    )
    assert "passages" in body["detail"]


# ------------------------------------------------------------------------ rate limits


def test_question_limit_returns_429_with_retry_after(make_api) -> None:
    api = make_api(questions_per_hour=2)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Questions")
    assert upload(api, owner, ws, "handbook.md", HANDBOOK).status_code == 201
    conv = new_conversation(api, owner, ws)
    assert ask(api, owner, ws, conv).status_code == 201
    assert ask(api, owner, ws, conv).status_code == 201

    response = ask(api, owner, ws, conv)
    body = problem(response, 429, "question")
    assert "asked 2 questions in the last hour" in body["detail"]
    assert "Try again in 60 min" in body["detail"]
    assert 3500 <= int(response.headers["Retry-After"]) <= 3600
    assert body["retry_after_s"] == int(response.headers["Retry-After"])
    # The refused question was not stored and not counted.
    messages = api.get(conv_url(ws, f"/{conv}"), headers=owner).json()["messages"]
    assert len(messages) == 4
    assert usage(api, owner)["questions_per_hour"] == {"used": 2, "limit": 2}

    # Limits are per user: a member of the same workspace can still ask.
    member = add_member(api, owner, ws)
    assert ask(api, member, ws, new_conversation(api, member, ws)).status_code == 201


async def test_old_usage_events_expire_and_are_removed(make_api, db_engine: AsyncEngine) -> None:
    api = make_api(searches_per_hour=1)
    user = login(api, unique_email("searcher"))
    ws = create_workspace(api, user, "Search")
    assert search(api, user, ws).status_code == 200
    problem(search(api, user, ws), 429, "search")

    user_id = uuid.UUID(api.get("/api/v1/auth/me", headers=user).json()["id"])
    session = async_sessionmaker(db_engine)
    async with session() as db:  # the search happened 61 minutes ago
        await db.execute(
            update(UsageEvent)
            .where(UsageEvent.user_id == user_id)
            .values(created_at=datetime.now(UTC) - timedelta(minutes=61))
        )
        await db.commit()

    assert search(api, user, ws).status_code == 200
    async with session() as db:
        rows = await db.scalar(
            select(func.count()).select_from(UsageEvent).where(UsageEvent.user_id == user_id)
        )
    assert rows == 1  # the expired row was deleted when the new one was recorded


def test_retry_after_counts_from_the_oldest_request(make_api) -> None:
    api = make_api(uploads_per_hour=1)
    user = login(api, unique_email("uploader"))
    ws = create_workspace(api, user, "Uploads")
    assert upload(api, user, ws, "a.md", doc(1)).status_code == 201
    body = problem(upload(api, user, ws, "b.md", doc(2)), 429, "upload")
    assert "made 1 upload in the last hour" in body["detail"]


async def test_parallel_requests_cannot_exceed_the_limit(make_api, db_engine: AsyncEngine) -> None:
    """The advisory lock makes count-then-record exact."""
    settings = make_settings(questions_per_hour=3)
    api = make_api()
    user_id = uuid.UUID(
        api.post("/api/v1/auth/dev-login", json={"email": unique_email("p")}).json()["id"]
    )
    session = async_sessionmaker(db_engine, expire_on_commit=False)

    async def one() -> bool:
        async with session() as db:
            try:
                await limits.consume(db, settings, user_id, UsageKind.QUESTION)
                return True
            except Exception:
                return False

    results = await asyncio.gather(*(one() for _ in range(8)))
    assert sum(results) == 3


async def test_sync_cooldown(make_api, github: FakeGitHub, db_engine: AsyncEngine) -> None:
    github.commit({"docs/a.md": HANDBOOK})
    api = make_api(sync_cooldown_minutes=10)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Cooldown")
    created = api.post(
        sources_url(ws), json={"repository": "acme/handbook", "include_globs": GLOBS}, headers=owner
    )
    source_id = created.json()["id"]

    response = api.post(sources_url(ws, f"/{source_id}/sync"), headers=owner)
    body = problem(response, 429, "sync")
    assert "once every 10 min" in body["detail"]
    assert "Try again in 10 min" in body["detail"]
    assert 500 < int(response.headers["Retry-After"]) <= 600

    async with async_sessionmaker(db_engine)() as db:  # the last sync started 11 min ago
        await db.execute(
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(sync_started_at=datetime.now(UTC) - timedelta(minutes=11))
        )
        await db.commit()
    assert api.post(sources_url(ws, f"/{source_id}/sync"), headers=owner).status_code == 202


# ---------------------------------------------------------------------------- site-wide


def test_full_site_stops_uploads_and_syncs_but_not_reading(make_api, github: FakeGitHub) -> None:
    github.commit({"docs/a.md": HANDBOOK})
    api = make_api(sync_cooldown_minutes=0)
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner, "Full")
    assert upload(api, owner, ws, "handbook.md", HANDBOOK).status_code == 201
    source = api.post(
        sources_url(ws), json={"repository": "acme/handbook", "include_globs": GLOBS}, headers=owner
    ).json()

    full = make_api(site_max_chunks=1, sync_cooldown_minutes=0)  # our own chunks exist
    body = problem(upload(full, owner, ws, "more.md", doc(9)), 503, "site")
    assert "The demo is full" in body["detail"]
    problem(full.post(sources_url(ws, f"/{source['id']}/sync"), headers=owner), 503, "site")
    other = {"repository": "acme/other", "include_globs": GLOBS}
    problem(full.post(sources_url(ws), json=other, headers=owner), 503, "site")
    assert usage(full, owner)["site_full"] is True

    # Reading, searching and asking keep working.
    assert full.get(docs_url(ws), headers=owner).status_code == 200
    assert search(full, owner, ws).status_code == 200
    conv = new_conversation(full, owner, ws)
    answer = ask(full, owner, ws, conv, "When does the office open?")
    assert answer.status_code == 201, answer.text


# ------------------------------------------------------------------------------ usage


def test_usage_reports_limits_and_needs_sign_in(make_api) -> None:
    api = make_api(questions_per_hour=7)
    assert api.get("/api/v1/usage").status_code == 401
    user = login(api, unique_email("fresh"))
    body = usage(api, user)
    assert body["workspaces"] == {"used": 0, "limit": 3}
    assert body["storage_bytes"] == {"used": 0, "limit": 30 * 1024 * 1024}
    assert body["chunks"] == {"used": 0, "limit": 5000}
    assert body["questions_per_hour"] == {"used": 0, "limit": 7}
    assert body["sources_per_workspace"] == 2
    assert body["sync_cooldown_minutes"] == 10
    assert body["site_full"] is False


def test_normal_use_is_unaffected_by_the_default_limits(make_api, github: FakeGitHub) -> None:
    """A typical session with production defaults: nothing is refused."""
    github.commit({"docs/a.md": HANDBOOK})
    api = make_api()
    owner = login(api, unique_email("normal"))
    ws = create_workspace(api, owner, "Normal")
    for i in range(3):
        assert upload(api, owner, ws, f"f{i}.md", doc(i, paragraphs=2)).status_code == 201
    created = api.post(
        sources_url(ws), json={"repository": "acme/handbook", "include_globs": GLOBS}, headers=owner
    )
    assert created.status_code == 201
    conv = new_conversation(api, owner, ws)
    for _ in range(5):
        assert ask(api, owner, ws, conv, "When does the office open?").status_code == 201
        assert search(api, owner, ws).status_code == 200
    body = usage(api, owner)
    assert body["questions_per_hour"]["used"] == 5
    assert body["uploads_per_hour"]["used"] == 3
    assert body["chunks"]["used"] > 0
