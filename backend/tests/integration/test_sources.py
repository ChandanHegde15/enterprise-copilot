"""GitHub sources: sync by commit, removal from search, permissions and isolation.

PostgreSQL + Qdrant with the fake embedder and an in-memory fake GitHub repository.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.github import GitHubError
from app.main import create_app
from app.models import Document, DocumentStatus, Source, SourceStatus, Workspace
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeGitHub
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, docs_url, stored_files, upload
from tests.integration.test_search import search, vector_count

pytestmark = pytest.mark.integration

GUIDE_V1 = b"# Guide\n\n## Timeouts\n\nThe default timeout is five seconds for every request.\n"
GUIDE_V2 = b"# Guide\n\n## Timeouts\n\nThe default timeout is now thirty seconds (changed).\n"
PROXIES = b"# Proxies\n\nRoute traffic through a proxy with the zanzibar setting.\n"
AUTH = b"# Auth\n\nBasic authentication sends the username and password on each request.\n"
NEW_PAGE = b"# Retries\n\nTransports can retry failed connections with the quokka option.\n"
CODE = b"def connect(url):\n    '''Open a pooled connection to url.'''\n    return url\n"
README = b"# Readme\n\nNot under docs, so it is never synced.\n"

COMMIT_1_FILES = {
    "docs/guide.md": GUIDE_V1,
    "docs/proxies.md": PROXIES,
    "docs/auth.md": AUTH,
    "docs/logo.png.md.bak": b"backup",  # does not match the globs
    "src/client.py": CODE,
    "README.md": README,
}
GLOBS = ["docs/**/*.md", "src/**/*.py"]


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
def api(
    migrated_database: str,
    qdrant_url: str,
    storage_dir: Path,
    embedder: FakeEmbedder,
    github: FakeGitHub,
) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(storage_dir),
        github_max_files=10,
        github_max_file_kb=1,
        sync_cooldown_minutes=0,  # the cooldown has its own tests (test_limits.py)
    )
    app = create_app(settings, embedder=embedder, github=github)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def sources_url(workspace_id: str, suffix: str = "") -> str:
    return f"/api/v1/workspaces/{workspace_id}/sources{suffix}"


def add_source(api: TestClient, headers: dict[str, str], workspace_id: str, **body: object) -> dict:
    payload = {"repository": "acme/handbook", "include_globs": GLOBS, **body}
    response = api.post(sources_url(workspace_id), json=payload, headers=headers)
    assert response.status_code == 201, response.text
    # TestClient runs the background sync before returning; read the final state.
    return get_source(api, headers, workspace_id, response.json()["id"])


def get_source(api: TestClient, headers: dict[str, str], workspace_id: str, source_id: str) -> dict:
    response = api.get(sources_url(workspace_id, f"/{source_id}"), headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def sync(api: TestClient, headers: dict[str, str], workspace_id: str, source_id: str) -> dict:
    response = api.post(sources_url(workspace_id, f"/{source_id}/sync"), headers=headers)
    assert response.status_code == 202, response.text
    return get_source(api, headers, workspace_id, source_id)


def source_documents(
    api: TestClient, headers: dict[str, str], workspace_id: str, source_id: str
) -> dict[str, dict]:
    response = api.get(docs_url(workspace_id), params={"source_id": source_id}, headers=headers)
    assert response.status_code == 200, response.text
    return {d["source_path"]: d for d in response.json()}


def owner_ws(api: TestClient) -> tuple[dict[str, str], str]:
    owner = login(api, unique_email("owner"))
    return owner, create_workspace(api, owner, "Sources")


# ----------------------------------------------------------------- first sync (R5)


def test_first_sync_indexes_matching_files(api: TestClient, github: FakeGitHub) -> None:
    commit = github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)

    assert source["status"] == SourceStatus.SYNCED, source
    assert source["error"] is None
    assert source["repository"] == "acme/handbook"
    assert source["url"] == "https://github.com/acme/handbook"
    assert source["ref"] == "main"  # the repository's default branch
    assert source["last_commit_sha"] == commit
    assert source["file_count"] == 4
    assert source["last_sync"]["added"] == [
        "docs/auth.md",
        "docs/guide.md",
        "docs/proxies.md",
        "src/client.py",
    ]

    docs = source_documents(api, owner, ws, source["id"])
    assert set(docs) == {"docs/auth.md", "docs/guide.md", "docs/proxies.md", "src/client.py"}
    guide = docs["docs/guide.md"]
    assert guide["filename"] == "docs/guide.md"  # citations show the repository path
    assert guide["status"] == DocumentStatus.INDEXED
    assert guide["media_type"] == "text/markdown"
    assert docs["src/client.py"]["media_type"] == "text/plain"

    hit = search(api, owner, ws, "default timeout seconds")[0]
    assert hit["filename"] == "docs/guide.md"
    assert hit["heading"] == "Guide > Timeouts"
    assert search(api, owner, ws, "pooled connection")[0]["filename"] == "src/client.py"


def test_files_that_cannot_be_indexed_are_skipped_with_a_reason(
    api: TestClient, github: FakeGitHub
) -> None:
    github.commit(
        {
            "docs/ok.md": PROXIES,
            "docs/diagram.png": b"\x89PNG",  # not matched by docs/**/*.md
            "docs/latin1.md": "caf\xe9".encode("latin-1"),  # not UTF-8
            "docs/empty.md": b"",
            "docs/big.md": b"# Big\n\n" + b"x" * 2000,  # over github_max_file_kb=1
        }
    )
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws, include_globs=["docs/**"])

    assert source["status"] == SourceStatus.SYNCED
    assert source["file_count"] == 1
    reasons = {s["path"]: s["reason"] for s in source["last_sync"]["skipped"]}
    assert reasons["docs/diagram.png"] == "not a supported text format"
    assert reasons["docs/empty.md"] == "empty file"
    assert reasons["docs/big.md"] == "larger than 1 KB"
    assert "UTF-8" in reasons["docs/latin1.md"]
    assert source["last_sync"]["counts"]["skipped"] == 4


def test_identical_files_and_an_identical_upload_are_not_duplicates(
    api: TestClient, github: FakeGitHub
) -> None:
    github.commit({"docs/a.md": PROXIES, "docs/copy/a.md": PROXIES})
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    assert source["file_count"] == 2
    # Uploading the same bytes is allowed (upload duplicate detection ignores synced files)...
    assert upload(api, owner, ws, filename="a.md", data=PROXIES).status_code == 201
    # ...but a second identical upload is still a duplicate.
    assert upload(api, owner, ws, filename="b.md", data=PROXIES).status_code == 409


# ----------------------------------------- checkpoint: a new commit syncs exactly the diff


def test_sync_after_a_commit_processes_exactly_the_changed_files(
    api: TestClient, github: FakeGitHub, embedder: FakeEmbedder, storage_dir: Path
) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    before = source_documents(api, owner, ws, source["id"])
    assert stored_files(storage_dir) == []  # repository files are never stored

    # Commit 2: guide changed, auth removed, retries added; proxies and client untouched.
    commit_2 = {**COMMIT_1_FILES, "docs/guide.md": GUIDE_V2, "docs/retries.md": NEW_PAGE}
    del commit_2["docs/auth.md"]
    sha_2 = github.commit(commit_2)
    github.fetched.clear()

    source = sync(api, owner, ws, source["id"])

    assert source["status"] == SourceStatus.SYNCED
    assert source["last_commit_sha"] == sha_2
    summary = source["last_sync"]
    assert summary["added"] == ["docs/retries.md"]
    assert summary["changed"] == ["docs/guide.md"]
    assert summary["removed"] == ["docs/auth.md"]
    assert summary["counts"] == {
        "added": 1,
        "changed": 1,
        "removed": 1,
        "unchanged": 2,
        "skipped": 0,
    }
    # Only the added and changed files were downloaded.
    assert sorted(github.fetched) == ["docs/guide.md", "docs/retries.md"]

    after = source_documents(api, owner, ws, source["id"])
    assert set(after) == {"docs/guide.md", "docs/proxies.md", "docs/retries.md", "src/client.py"}
    # Unchanged files keep their document and vectors; the changed one keeps its ID.
    assert after["docs/proxies.md"] == before["docs/proxies.md"]
    assert after["docs/guide.md"]["id"] == before["docs/guide.md"]["id"]
    assert after["docs/guide.md"]["sha256"] != before["docs/guide.md"]["sha256"]
    guide_id = after["docs/guide.md"]["id"]
    assert vector_count(api, ws, guide_id) == after["docs/guide.md"]["chunk_count"]
    assert stored_files(storage_dir) == []

    # New content is searchable and the old version of the changed file is gone.
    texts = [h["text"] for h in search(api, owner, ws, "default timeout", top_k=10)]
    assert any("thirty seconds" in t for t in texts)
    assert not any("five seconds" in t for t in texts)
    assert search(api, owner, ws, "quokka option")[0]["filename"] == "docs/retries.md"


def test_sync_without_new_commits_does_nothing(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    github.fetched.clear()

    source = sync(api, owner, ws, source["id"])
    assert github.fetched == []
    assert source["last_sync"]["counts"] == {
        "added": 0,
        "changed": 0,
        "removed": 0,
        "unchanged": 4,
        "skipped": 0,
    }


# --------------------------------------------- checkpoint: a removed file leaves search


def test_removed_file_disappears_from_search(
    api: TestClient, github: FakeGitHub, storage_dir: Path
) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    proxies = source_documents(api, owner, ws, source["id"])["docs/proxies.md"]
    assert search(api, owner, ws, "zanzibar")[0]["filename"] == "docs/proxies.md"

    remaining = dict(COMMIT_1_FILES)
    del remaining["docs/proxies.md"]
    github.commit(remaining)
    sync(api, owner, ws, source["id"])

    assert all("zanzibar" not in h["text"] for h in search(api, owner, ws, "zanzibar"))
    assert api.get(docs_url(ws, f"/{proxies['id']}"), headers=owner).status_code == 404
    assert vector_count(api, ws, proxies["id"]) == 0
    assert not any(proxies["id"] in str(p) for p in stored_files(storage_dir))


def test_file_that_stops_matching_the_globs_is_removed(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)

    response = api.patch(
        sources_url(ws, f"/{source['id']}"), json={"include_globs": ["docs/**/*.md"]}, headers=owner
    )
    assert response.status_code == 200, response.text
    source = sync(api, owner, ws, source["id"])
    assert source["last_sync"]["removed"] == ["src/client.py"]
    assert "src/client.py" not in source_documents(api, owner, ws, source["id"])


def test_changing_the_ref_syncs_to_that_commit(api: TestClient, github: FakeGitHub) -> None:
    sha_1 = github.commit(COMMIT_1_FILES)
    github.commit({**COMMIT_1_FILES, "docs/retries.md": NEW_PAGE})
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws, ref=sha_1)  # pinned to the older commit
    assert source["last_commit_sha"] == sha_1
    assert source["file_count"] == 4

    api.patch(sources_url(ws, f"/{source['id']}"), json={"ref": "main"}, headers=owner)
    source = sync(api, owner, ws, source["id"])
    assert source["ref"] == "main"
    assert source["last_sync"]["added"] == ["docs/retries.md"]
    assert source["file_count"] == 5


def test_a_file_that_becomes_unreadable_is_removed(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    github.commit({**COMMIT_1_FILES, "docs/proxies.md": b"\xff\xfe binary now"})

    source = sync(api, owner, ws, source["id"])
    assert source["status"] == SourceStatus.SYNCED
    assert source["last_sync"]["removed"] == ["docs/proxies.md"]
    assert source["last_sync"]["changed"] == []
    assert all("zanzibar" not in h["text"] for h in search(api, owner, ws, "zanzibar"))


# ------------------------------------------------------------ failures and recovery


def test_failed_indexing_is_retried_by_the_next_sync(
    api: TestClient, github: FakeGitHub, embedder: FakeEmbedder
) -> None:
    github.commit({"docs/proxies.md": PROXIES})
    owner, ws = owner_ws(api)
    embedder.fail_next = 1
    source = add_source(api, owner, ws)
    doc = source_documents(api, owner, ws, source["id"])["docs/proxies.md"]
    assert doc["status"] == DocumentStatus.FAILED
    github.fetched.clear()

    sync(api, owner, ws, source["id"])
    doc = source_documents(api, owner, ws, source["id"])["docs/proxies.md"]
    assert doc["status"] == DocumentStatus.INDEXED
    assert github.fetched == []  # same content: indexed again without downloading


def test_github_errors_mark_the_source_failed(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)

    github.error = GitHubError("GitHub's rate limit was reached.", reason="rate_limited")
    failed = sync(api, owner, ws, source["id"])
    assert failed["status"] == SourceStatus.FAILED
    assert failed["error"] == "GitHub's rate limit was reached."
    # The documents of the last good sync stay searchable.
    assert failed["file_count"] == 4
    assert search(api, owner, ws, "zanzibar")[0]["filename"] == "docs/proxies.md"

    github.error = None
    assert sync(api, owner, ws, source["id"])["status"] == SourceStatus.SYNCED


def test_corrupted_download_fails_the_sync(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    github.corrupt.add("docs/guide.md")
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    assert source["status"] == SourceStatus.FAILED
    assert "does not match" in source["error"]


def test_unknown_ref_and_too_many_files_fail_with_a_reason(
    api: TestClient, github: FakeGitHub
) -> None:
    github.commit({f"docs/page{i}.md": PROXIES + str(i).encode() for i in range(11)})
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    assert source["status"] == SourceStatus.FAILED
    assert "11 files match" in source["error"]
    assert source["file_count"] == 0

    api.patch(sources_url(ws, f"/{source['id']}"), json={"ref": "no-such-branch"}, headers=owner)
    failed = sync(api, owner, ws, source["id"])
    assert "no-such-branch" in failed["error"]


# ---------------------------------------------------------------------- API rules


def test_add_source_validation(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    url = sources_url(ws)

    for body in (
        {"repository": "not a repo"},
        {"repository": "acme/handbook", "include_globs": []},
        {"repository": "acme/handbook", "include_globs": ["../x"]},
        {"repository": "acme/handbook", "ref": "a..b"},
    ):
        assert api.post(url, json=body, headers=owner).status_code == 422, body

    missing = api.post(url, json={"repository": "acme/unknown"}, headers=owner)
    assert missing.status_code == 422
    assert "not found" in missing.json()["detail"]

    github.private = True
    private = api.post(url, json={"repository": "acme/handbook"}, headers=owner)
    assert private.status_code == 422
    github.private = False

    add_source(api, owner, ws)
    again = api.post(url, json={"repository": "https://github.com/ACME/handbook"}, headers=owner)
    assert again.status_code == 409


def test_sync_conflicts_while_a_sync_is_running_unless_it_is_stale(
    api: TestClient, github: FakeGitHub
) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    source_id = uuid.UUID(source["id"])

    async def set_syncing(started: datetime) -> None:
        async with api.app.state.session_factory() as db:
            await db.execute(
                update(Source)
                .where(Source.id == source_id)
                .values(status=SourceStatus.SYNCING, sync_started_at=started)
            )
            await db.commit()

    api.portal.call(set_syncing, datetime.now(UTC))
    assert api.post(sources_url(ws, f"/{source_id}/sync"), headers=owner).status_code == 409
    assert api.delete(sources_url(ws, f"/{source_id}"), headers=owner).status_code == 409
    patch = api.patch(sources_url(ws, f"/{source_id}"), json={"ref": "main"}, headers=owner)
    assert patch.status_code == 409

    # A "syncing" status from a crashed server expires.
    api.portal.call(set_syncing, datetime.now(UTC) - timedelta(hours=1))
    assert sync(api, owner, ws, str(source_id))["status"] == SourceStatus.SYNCED


def test_synced_documents_are_managed_by_their_source(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    doc = source_documents(api, owner, ws, source["id"])["docs/guide.md"]
    response = api.delete(docs_url(ws, f"/{doc['id']}"), headers=owner)
    assert response.status_code == 409
    assert response.json()["source_id"] == source["id"]
    # Reindexing a synced document is allowed.
    assert api.post(docs_url(ws, f"/{doc['id']}/reindex"), headers=owner).status_code == 202


def test_members_can_add_and_sync_but_only_creator_or_owner_change_or_delete(
    api: TestClient, github: FakeGitHub
) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    member = add_member(api, owner, ws)
    other = add_member(api, owner, ws)

    source = add_source(api, member, ws)  # any member can add a source
    url = sources_url(ws, f"/{source['id']}")
    assert api.get(sources_url(ws), headers=other).json()[0]["id"] == source["id"]
    assert sync(api, other, ws, source["id"])["status"] == SourceStatus.SYNCED

    assert api.patch(url, json={"ref": "main"}, headers=other).status_code == 403
    assert api.delete(url, headers=other).status_code == 403
    assert api.patch(url, json={"ref": "main"}, headers=member).status_code == 200
    assert api.delete(url, headers=owner).status_code == 204


# --------------------------------------------------------------- deletion (R11)


def test_deleting_a_source_purges_its_documents_vectors_and_files(
    api: TestClient, github: FakeGitHub, storage_dir: Path
) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    kept = upload(api, owner, ws, filename="kept.md", data=README)
    assert kept.status_code == 201
    source = add_source(api, owner, ws)
    docs = source_documents(api, owner, ws, source["id"])
    assert len(stored_files(storage_dir)) == 1  # the upload; repository files are not stored

    assert api.delete(sources_url(ws, f"/{source['id']}"), headers=owner).status_code == 204

    assert api.get(sources_url(ws, f"/{source['id']}"), headers=owner).status_code == 404
    assert api.get(sources_url(ws), headers=owner).json() == []
    for doc in docs.values():
        assert vector_count(api, ws, doc["id"]) == 0
        assert api.get(docs_url(ws, f"/{doc['id']}"), headers=owner).status_code == 404
    assert len(stored_files(storage_dir)) == 1  # only the upload is left
    hits = search(api, owner, ws, "zanzibar proxy timeout pooled", top_k=20)
    assert [h["filename"] for h in hits] == ["kept.md"]
    # The repository can be added again afterwards.
    assert add_source(api, owner, ws)["file_count"] == 4


# ------------------------------------------------------------ isolation (R3, security)


def test_leak_outsider_gets_404_on_every_source_route(api: TestClient, github: FakeGitHub) -> None:
    github.commit(COMMIT_1_FILES)
    owner, ws = owner_ws(api)
    source = add_source(api, owner, ws)
    outsider = login(api, unique_email("outsider"))
    own_ws = create_workspace(api, outsider, "Outsider")

    for workspace in (ws, own_ws):  # the victim's URL and the outsider's own workspace URL
        base = sources_url(workspace)
        one = sources_url(workspace, f"/{source['id']}")
        responses = [
            api.get(one, headers=outsider),
            api.patch(one, json={"ref": "main"}, headers=outsider),
            api.post(f"{one}/sync", headers=outsider),
            api.delete(one, headers=outsider),
        ]
        if workspace == ws:
            responses += [
                api.get(base, headers=outsider),
                api.post(base, json={"repository": "acme/handbook"}, headers=outsider),
            ]
        for response in responses:
            assert response.status_code == 404, (response.request.method, response.text)
            assert "handbook" not in response.text

    # Nothing changed for the owner.
    assert get_source(api, owner, ws, source["id"])["status"] == SourceStatus.SYNCED
    assert api.get(sources_url(own_ws), headers=outsider).json() == []


def test_leak_synced_files_never_reach_another_workspace(
    api: TestClient, github: FakeGitHub
) -> None:
    github.commit(COMMIT_1_FILES)
    owner_a, ws_a = owner_ws(api)
    source = add_source(api, owner_a, ws_a)
    owner_b, ws_b = owner_ws(api)
    upload(api, owner_b, ws_b, filename="b.md", data=b"# B\n\nWorkspace B talks about proxies.\n")

    for query in ("zanzibar", "default timeout seconds", "pooled connection"):
        for hit in search(api, owner_b, ws_b, query, top_k=20):
            assert hit["filename"] == "b.md"
    # Filtering B's documents by A's source shows nothing.
    listed = api.get(docs_url(ws_b), params={"source_id": source["id"]}, headers=owner_b)
    assert listed.json() == []
    # B can add the same public repository independently; A's documents are untouched.
    b_source = add_source(api, owner_b, ws_b)
    assert b_source["id"] != source["id"]
    assert get_source(api, owner_a, ws_a, source["id"])["file_count"] == 4


async def test_document_cannot_point_at_another_workspaces_source(
    db_session: AsyncSession,
) -> None:
    ws_a = Workspace(name="A")
    ws_b = Workspace(name="B")
    db_session.add_all([ws_a, ws_b])
    await db_session.flush()
    source = Source(
        workspace_id=ws_a.id,
        repo_owner="acme",
        repo_name="handbook",
        ref="main",
        include_globs=["**/*.md"],
        status=SourceStatus.SYNCED,
    )
    db_session.add(source)
    await db_session.flush()
    document_id = uuid.uuid4()
    db_session.add(
        Document(
            id=document_id,
            workspace_id=ws_b.id,  # not the source's workspace
            filename="x.md",
            media_type="text/markdown",
            size_bytes=1,
            sha256="0" * 64,
            storage_key=f"{ws_b.id}/{document_id}",
            status=DocumentStatus.READY,
            source_id=source.id,
            source_path="x.md",
            blob_sha="1" * 40,
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()


async def test_source_fields_are_set_together(db_session: AsyncSession) -> None:
    ws = Workspace(name="A")
    db_session.add(ws)
    await db_session.flush()
    document_id = uuid.uuid4()
    db_session.add(
        Document(
            id=document_id,
            workspace_id=ws.id,
            filename="x.md",
            media_type="text/markdown",
            size_bytes=1,
            sha256="0" * 64,
            storage_key=f"{ws.id}/{document_id}",
            status=DocumentStatus.READY,
            source_path="x.md",  # without a source
        )
    )
    with pytest.raises(IntegrityError):
        await db_session.flush()
