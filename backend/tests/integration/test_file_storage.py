"""Uploaded files in a separate PostgreSQL database (production storage, FINAL_PLAN.md §5b).

Uses a second test database (``copilot_files_test``) like the second Neon project in production.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.main import create_app
from app.storage import document_key
from app.storage.postgres import PostgresStorage, stored_files
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeGitHub
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, docs_url, upload

pytestmark = pytest.mark.integration

KB = 1024


def text_file(label: str, size: int) -> bytes:
    """A distinct text file of about ``size`` bytes."""
    line = f"{label}: the handbook explains policy number {{}} in plain words.\n"
    out, i = [], 0
    while sum(len(x) for x in out) < size:
        out.append(line.format(i))
        i += 1
    return "".join(out).encode()


@pytest.fixture
async def storage(files_database_url: str) -> AsyncIterator[PostgresStorage]:
    store = PostgresStorage.from_url(files_database_url, connect_timeout_s=5)
    yield store
    await store.close()


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def api(
    migrated_database: str, qdrant_url: str, files_database_url: str, github: FakeGitHub
) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_backend="postgres",
        files_database_url=files_database_url,
        max_upload_mb=1,
        workspace_storage_mb=1,
        chunk_size_chars=8000,
        chunk_overlap_chars=0,
    )
    app = create_app(settings, embedder=FakeEmbedder(), github=github)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


async def stored_rows(files_database_url: str, workspace_id: str) -> dict[str, int]:
    """key → size of every stored file of a workspace (read straight from the files database)."""
    engine = create_async_engine(files_database_url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                select(stored_files.c.key, stored_files.c.size).where(
                    stored_files.c.workspace_id == uuid.UUID(workspace_id)
                )
            )
            return {key: size for key, size in rows}
    finally:
        await engine.dispose()


# ------------------------------------------------------------------- the storage itself


async def test_round_trip_overwrite_and_delete(storage: PostgresStorage) -> None:
    key = document_key(uuid.uuid4(), uuid.uuid4())
    assert not await storage.exists(key)
    with pytest.raises(FileNotFoundError):
        await storage.get(key)

    await storage.put(key, b"\x00binary\xffdata")
    assert await storage.exists(key)
    assert await storage.get(key) == b"\x00binary\xffdata"

    await storage.put(key, b"replaced")  # same key: overwritten, not duplicated
    assert await storage.get(key) == b"replaced"

    await storage.delete(key)
    assert not await storage.exists(key)
    await storage.delete(key)  # deleting a missing file is not an error
    await storage.ping()


async def test_another_workspaces_file_is_not_reachable_by_its_document_id(
    storage: PostgresStorage,
) -> None:
    workspace_a, workspace_b, document = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await storage.put(document_key(workspace_a, document), b"secret of A")
    # The key always starts with the caller's workspace, so B never names A's file.
    assert not await storage.exists(document_key(workspace_b, document))
    with pytest.raises(FileNotFoundError):
        await storage.get(document_key(workspace_b, document))
    await storage.delete(document_key(workspace_b, document))
    assert await storage.get(document_key(workspace_a, document)) == b"secret of A"


@pytest.mark.parametrize("key", ["../etc/passwd", "a b", "", "not-a-uuid/x"])
async def test_invalid_keys_are_refused(storage: PostgresStorage, key: str) -> None:
    with pytest.raises(ValueError):
        await storage.put(key, b"x")


async def test_the_table_is_created_on_first_use(files_database_url: str) -> None:
    engine = create_async_engine(files_database_url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE IF EXISTS stored_files"))
    await engine.dispose()

    fresh = PostgresStorage.from_url(files_database_url, connect_timeout_s=5)
    try:
        key = document_key(uuid.uuid4(), uuid.uuid4())
        await fresh.put(key, b"first file")
        assert await fresh.get(key) == b"first file"
    finally:
        await fresh.close()


# ------------------------------------------------------------------------ through the API


async def test_upload_and_delete_go_to_the_files_database(
    api: TestClient, files_database_url: str
) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    data = text_file("upload", 2 * KB)
    doc = upload(api, user, ws, filename="policy.txt", data=data).json()

    assert await stored_rows(files_database_url, ws) == {f"{ws}/{doc['id']}": len(data)}
    reader = PostgresStorage.from_url(files_database_url, connect_timeout_s=5)
    try:
        assert await reader.get(f"{ws}/{doc['id']}") == data
    finally:
        await reader.close()

    assert api.delete(docs_url(ws, f"/{doc['id']}"), headers=user).status_code == 204
    assert await stored_rows(files_database_url, ws) == {}


def test_ready_checks_the_files_database(api: TestClient) -> None:
    body = api.get("/ready").json()
    assert body == {
        "status": "ready",
        "checks": {"database": "ok", "qdrant": "ok", "files": "ok"},
    }


async def test_workspace_storage_limit_gives_a_clear_413(
    api: TestClient, files_database_url: str
) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    first = upload(api, user, ws, filename="a.txt", data=text_file("a", 400 * KB))
    second = upload(api, user, ws, filename="b.txt", data=text_file("b", 400 * KB))
    assert first.status_code == second.status_code == 201

    refused = upload(api, user, ws, filename="c.txt", data=text_file("c", 400 * KB))
    assert refused.status_code == 413
    assert "limited to 1 MB in total" in refused.json()["detail"]
    assert refused.json()["limit_bytes"] == 1024 * 1024
    assert len(await stored_rows(files_database_url, ws)) == 2  # nothing stored for c.txt

    # Each workspace has its own limit.
    other = create_workspace(api, user, "Other")
    assert (
        upload(api, user, other, filename="c.txt", data=text_file("c", 400 * KB)).status_code == 201
    )

    # Deleting a document makes room again.
    assert api.delete(docs_url(ws, f"/{first.json()['id']}"), headers=user).status_code == 204
    assert upload(api, user, ws, filename="c.txt", data=text_file("c", 400 * KB)).status_code == 201


async def test_leak_outsider_cannot_upload_to_or_delete_from_another_workspace(
    api: TestClient, files_database_url: str
) -> None:
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner)
    secret = text_file("secret", KB)
    doc = upload(api, owner, ws, filename="secret.txt", data=secret).json()
    outsider = login(api, unique_email("outsider"))
    create_workspace(api, outsider, "Mine")

    attempt = upload(api, outsider, ws, filename="x.txt", data=text_file("x", KB))
    assert attempt.status_code == 404
    assert api.delete(docs_url(ws, f"/{doc['id']}"), headers=outsider).status_code == 404
    assert api.get(docs_url(ws, f"/{doc['id']}"), headers=outsider).status_code == 404
    assert await stored_rows(files_database_url, ws) == {f"{ws}/{doc['id']}": len(secret)}

    # A member of the workspace sees it; still only one stored file.
    member = add_member(api, owner, ws)
    assert api.get(docs_url(ws, f"/{doc['id']}"), headers=member).status_code == 200
    assert len(await stored_rows(files_database_url, ws)) == 1


# ------------------------------------------------------------ repository files: not stored


async def test_repository_files_are_not_stored_and_retry_still_works(
    api: TestClient, github: FakeGitHub, files_database_url: str
) -> None:
    github.commit({"docs/guide.md": b"# Guide\n\nThe default timeout is five seconds.\n"})
    owner = login(api, unique_email("owner"))
    ws = create_workspace(api, owner)
    created = api.post(
        f"/api/v1/workspaces/{ws}/sources",
        json={"repository": "acme/handbook", "include_globs": ["docs/**/*.md"]},
        headers=owner,
    )
    assert created.status_code == 201, created.text
    docs = api.get(docs_url(ws), headers=owner).json()
    assert [(d["source_path"], d["status"]) for d in docs] == [("docs/guide.md", "indexed")]
    assert await stored_rows(files_database_url, ws) == {}

    # Retry (re-index) needs only the chunks in the app database, not the original file.
    github.fetched.clear()
    retried = api.post(docs_url(ws, f"/{docs[0]['id']}/reindex"), headers=owner)
    assert retried.status_code == 202
    assert api.get(docs_url(ws, f"/{docs[0]['id']}"), headers=owner).json()["status"] == "indexed"
    assert github.fetched == []
