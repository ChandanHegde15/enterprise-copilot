"""Document upload, duplicate detection, deletion and cross-workspace isolation (PostgreSQL)."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.main import create_app
from app.models import Chunk, Document, DocumentStatus, User, Workspace
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.pdf_factory import make_pdf

pytestmark = pytest.mark.integration

THREE_PAGE_PDF = make_pdf(
    [[f"Page {page} fact number {i} about the handbook." for i in range(40)] for page in (1, 2, 3)],
    outline=[("Overview", 0), ("Policies", 2)],
)


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    return tmp_path / "uploads"


@pytest.fixture
def api(migrated_database: str, qdrant_url: str, storage_dir: Path) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(storage_dir),
        max_upload_mb=1,
        chunk_size_chars=500,
        chunk_overlap_chars=100,
    )
    app = create_app(settings, embedder=FakeEmbedder())
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def docs_url(workspace_id: str, suffix: str = "") -> str:
    return f"/api/v1/workspaces/{workspace_id}/documents{suffix}"


def upload(
    api: TestClient,
    headers: dict[str, str],
    workspace_id: str,
    filename: str = "handbook.pdf",
    data: bytes = THREE_PAGE_PDF,
    content_type: str = "application/octet-stream",
) -> httpx.Response:
    return api.post(
        docs_url(workspace_id), files={"file": (filename, data, content_type)}, headers=headers
    )


def stored_files(storage_dir: Path) -> list[Path]:
    return [p for p in storage_dir.rglob("*") if p.is_file()] if storage_dir.exists() else []


def add_member(api: TestClient, owner: dict[str, str], workspace_id: str) -> dict[str, str]:
    email = unique_email("member")
    member = login(api, email)
    response = api.post(
        f"/api/v1/workspaces/{workspace_id}/members", json={"email": email}, headers=owner
    )
    assert response.status_code == 201, response.text
    return member


# ------------------------------------------------------------------------- upload (R5)


async def test_pdf_becomes_chunks_with_correct_pages(
    api: TestClient, storage_dir: Path, db_engine: AsyncEngine
) -> None:
    user = login(api)
    ws = create_workspace(api, user)

    response = upload(api, user, ws)
    assert response.status_code == 201, response.text
    doc = response.json()
    assert doc["filename"] == "handbook.pdf"
    assert doc["media_type"] == "application/pdf"
    assert doc["status"] == DocumentStatus.READY
    assert doc["page_count"] == 3
    assert doc["size_bytes"] == len(THREE_PAGE_PDF)
    assert doc["sha256"] == hashlib.sha256(THREE_PAGE_PDF).hexdigest()
    assert doc["chunk_count"] > 3  # each page is longer than one chunk

    chunks = api.get(docs_url(ws, f"/{doc['id']}/chunks?limit=500"), headers=user).json()
    assert len(chunks) == doc["chunk_count"]
    assert [c["ordinal"] for c in chunks] == list(range(len(chunks)))
    assert {c["page"] for c in chunks} == {1, 2, 3}
    for chunk in chunks:
        # The page number is right: the chunk's text comes from exactly that page.
        assert f"Page {chunk['page']} fact" in chunk["text"]
        assert all(f"Page {p} fact" not in chunk["text"] for p in {1, 2, 3} - {chunk["page"]})
        assert len(chunk["text"]) <= 500
        assert chunk["char_count"] == len(chunk["text"])
    assert {c["heading"] for c in chunks if c["page"] in (1, 2)} == {"Overview"}
    assert {c["heading"] for c in chunks if c["page"] == 3} == {"Policies"}

    # The original file is stored byte for byte.
    files = stored_files(storage_dir)
    assert len(files) == 1
    assert files[0].read_bytes() == THREE_PAGE_PDF
    assert files[0].relative_to(storage_dir).as_posix() == f"{ws}/{doc['id']}"

    # Rows carry the workspace (R3).
    async with db_engine.connect() as conn:
        workspaces = (
            await conn.execute(
                select(Chunk.workspace_id).where(Chunk.document_id == doc["id"]).distinct()
            )
        ).scalars()
        assert [str(w) for w in workspaces] == [ws]


def test_markdown_chunks_carry_headings(api: TestClient) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    md = b"# Handbook\n\nHello.\n\n## Leave\n\nTwenty days per year.\n"
    response = upload(api, user, ws, "handbook.md", md, "text/markdown")
    assert response.status_code == 201, response.text
    doc = response.json()
    assert doc["media_type"] == "text/markdown"
    assert doc["page_count"] is None
    chunks = api.get(docs_url(ws, f"/{doc['id']}/chunks"), headers=user).json()
    assert [(c["heading"], c["text"], c["page"]) for c in chunks] == [
        ("Handbook", "Hello.", None),
        ("Handbook > Leave", "Twenty days per year.", None),
    ]


def test_list_and_get_documents(api: TestClient) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    first = upload(api, user, ws, "a.txt", b"first file").json()
    second = upload(api, user, ws, "b.txt", b"second file").json()
    listed = api.get(docs_url(ws), headers=user).json()
    assert [d["id"] for d in listed] == [second["id"], first["id"]]  # newest first
    # Same document; meanwhile background indexing moved it from "ready" to "indexed".
    fetched = api.get(docs_url(ws, f"/{first['id']}"), headers=user).json()
    assert first["status"] == DocumentStatus.READY
    assert fetched == {**first, "status": DocumentStatus.INDEXED}
    assert api.get(docs_url(ws, f"/{uuid.uuid4()}"), headers=user).status_code == 404


def test_passage_comes_with_its_neighbours(api: TestClient) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    doc = upload(api, user, ws).json()
    chunks = api.get(docs_url(ws, f"/{doc['id']}/chunks"), headers=user).json()
    assert len(chunks) >= 4

    middle = chunks[2]
    response = api.get(docs_url(ws, f"/{doc['id']}/chunks/{middle['id']}"), headers=user)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document"]["id"] == doc["id"]
    assert body["document"]["filename"] == "handbook.pdf"
    assert body["chunk"] == middle
    assert body["before"] == [chunks[1]]
    assert body["after"] == [chunks[3]]

    wide = api.get(
        docs_url(ws, f"/{doc['id']}/chunks/{middle['id']}"), params={"context": 2}, headers=user
    ).json()
    assert wide["before"] == chunks[0:2]
    assert wide["after"] == chunks[3:5]

    first = api.get(docs_url(ws, f"/{doc['id']}/chunks/{chunks[0]['id']}"), headers=user).json()
    assert first["before"] == []
    assert first["after"] == [chunks[1]]

    # A chunk of another document of the same workspace is not reachable under this one.
    other = upload(api, user, ws, "other.txt", b"Another file entirely.").json()
    other_chunk = api.get(docs_url(ws, f"/{other['id']}/chunks"), headers=user).json()[0]
    misplaced = api.get(docs_url(ws, f"/{doc['id']}/chunks/{other_chunk['id']}"), headers=user)
    assert misplaced.status_code == 404
    unknown = api.get(docs_url(ws, f"/{doc['id']}/chunks/{uuid.uuid4()}"), headers=user)
    assert unknown.status_code == 404
    too_wide = docs_url(ws, f"/{doc['id']}/chunks/{middle['id']}")
    assert api.get(too_wide, params={"context": 9}, headers=user).status_code == 422


def test_members_can_upload_and_read(api: TestClient) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    member = add_member(api, owner, ws)
    doc = upload(api, member, ws, "notes.txt", b"member notes").json()
    assert api.get(docs_url(ws, f"/{doc['id']}"), headers=owner).status_code == 200


# --------------------------------------------------------------- duplicates (R6)


def test_duplicate_upload_is_detected(api: TestClient, storage_dir: Path) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    first = upload(api, user, ws).json()

    # Same bytes under another name: still a duplicate (detected by content hash).
    for name in ("handbook.pdf", "renamed-copy.pdf"):
        response = upload(api, user, ws, name)
        assert response.status_code == 409
        body = response.json()
        assert body["document_id"] == first["id"]
        assert "already" in body["detail"]

    assert len(api.get(docs_url(ws), headers=user).json()) == 1
    assert len(stored_files(storage_dir)) == 1


def test_same_file_in_another_workspace_is_not_a_duplicate(api: TestClient) -> None:
    user = login(api)
    ws_1, ws_2 = create_workspace(api, user, "One"), create_workspace(api, user, "Two")
    assert upload(api, user, ws_1).status_code == 201
    assert upload(api, user, ws_2).status_code == 201


# ------------------------------------------------------------------- bad files


@pytest.mark.parametrize(
    ("filename", "data", "status", "detail"),
    [
        ("setup.exe", b"MZ\x90\x00 program", 415, "supported"),
        ("fake.pdf", b"MZ\x90\x00 an executable renamed", 415, "not a valid PDF"),
        ("image.png", b"\x89PNG\r\n\x1a\n", 415, "supported"),
        ("notes.txt", b"\xff\xfe\x00b\x00i\x00n", 415, "text"),
        ("empty.txt", b"", 422, "empty"),
        ("blank.md", b"\n \n", 422, "no text"),
        ("broken.pdf", b"%PDF-1.4 nothing else", 422, "could not be read"),
        ("scan.pdf", make_pdf([[], []]), 422, "Scanned"),
    ],
)
def test_bad_files_are_rejected_and_nothing_is_kept(
    api: TestClient, storage_dir: Path, filename: str, data: bytes, status: int, detail: str
) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    response = upload(api, user, ws, filename, data)
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/problem+json"
    assert detail in response.json()["detail"]
    assert api.get(docs_url(ws), headers=user).json() == []
    assert stored_files(storage_dir) == []


def test_file_over_the_size_limit_is_rejected(api: TestClient, storage_dir: Path) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    too_big = b"a" * (1024 * 1024 + 1)  # the test app allows 1 MB
    response = upload(api, user, ws, "big.txt", too_big)
    assert response.status_code == 413
    assert stored_files(storage_dir) == []
    assert upload(api, user, ws, "ok.txt", b"a" * (1024 * 1024)).status_code == 201


def test_upload_must_be_multipart_with_a_file_field(api: TestClient) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    raw = api.post(docs_url(ws), content=b"%PDF-1.4", headers=user)
    assert raw.status_code == 415
    wrong_field = api.post(
        docs_url(ws), files={"document": ("a.txt", b"hi", "text/plain")}, headers=user
    )
    assert wrong_field.status_code == 422


# ------------------------------------------------------------------- delete (R11)


async def test_delete_removes_rows_and_the_file(
    api: TestClient, storage_dir: Path, db_engine: AsyncEngine
) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    doc = upload(api, user, ws).json()
    assert len(stored_files(storage_dir)) == 1

    response = api.delete(docs_url(ws, f"/{doc['id']}"), headers=user)
    assert response.status_code == 204

    assert api.get(docs_url(ws, f"/{doc['id']}"), headers=user).status_code == 404
    assert api.get(docs_url(ws, f"/{doc['id']}/chunks"), headers=user).status_code == 404
    assert stored_files(storage_dir) == []
    async with db_engine.connect() as conn:
        for model in (Document, Chunk):
            column = model.id if model is Document else model.document_id
            count = await conn.scalar(select(func.count()).where(column == doc["id"]))
            assert count == 0, model.__tablename__

    # Deleting again is a 404, and the same file can now be uploaded again.
    assert api.delete(docs_url(ws, f"/{doc['id']}"), headers=user).status_code == 404
    assert upload(api, user, ws).status_code == 201


def test_only_uploader_or_owner_can_delete(api: TestClient, storage_dir: Path) -> None:
    owner = login(api)
    ws = create_workspace(api, owner)
    member = add_member(api, owner, ws)
    other_member = add_member(api, owner, ws)

    owners_doc = upload(api, owner, ws, "owner.txt", b"owner's file").json()
    members_doc = upload(api, member, ws, "member.txt", b"member's file").json()
    another_doc = upload(api, member, ws, "member2.txt", b"member's other file").json()

    refused = api.delete(docs_url(ws, f"/{owners_doc['id']}"), headers=member)
    assert refused.status_code == 403
    assert (
        api.delete(docs_url(ws, f"/{members_doc['id']}"), headers=other_member).status_code == 403
    )
    assert len(stored_files(storage_dir)) == 3  # refused deletes removed nothing

    assert api.delete(docs_url(ws, f"/{members_doc['id']}"), headers=member).status_code == 204
    assert api.delete(docs_url(ws, f"/{another_doc['id']}"), headers=owner).status_code == 204
    remaining = [d["id"] for d in api.get(docs_url(ws), headers=owner).json()]
    assert remaining == [owners_doc["id"]]


# ------------------------------------------------------- leak tests (R3, never cut)


def test_leak_outsider_gets_404_on_every_document_route(api: TestClient, storage_dir: Path) -> None:
    user_a, user_b = login(api), login(api)
    ws_a = create_workspace(api, user_a, "A's workspace")
    doc = upload(api, user_a, ws_a, "a-secret-plan.txt", b"Project Falcon launches in May.").json()
    chunk = api.get(docs_url(ws_a, f"/{doc['id']}/chunks"), headers=user_a).json()[0]

    not_found = api.get(docs_url(str(uuid.uuid4())), headers=user_b)
    assert not_found.status_code == 404

    requests = [
        ("GET", docs_url(ws_a)),
        ("GET", docs_url(ws_a, f"/{doc['id']}")),
        ("GET", docs_url(ws_a, f"/{doc['id']}/chunks")),
        ("GET", docs_url(ws_a, f"/{doc['id']}/chunks/{chunk['id']}")),
        ("DELETE", docs_url(ws_a, f"/{doc['id']}")),
    ]
    for method, path in requests:
        response = api.request(method, path, headers=user_b)
        assert response.status_code == 404, (method, path)
        assert response.json()["detail"] == not_found.json()["detail"]
        assert "Falcon" not in response.text
        assert "a-secret-plan" not in response.text

    # B cannot upload into A's workspace either (and A's duplicate check is not an oracle).
    response = upload(api, user_b, ws_a, "probe.txt", b"Project Falcon launches in May.")
    assert response.status_code == 404
    assert "document_id" not in response.json()

    # A's document and file are untouched.
    assert [d["id"] for d in api.get(docs_url(ws_a), headers=user_a).json()] == [doc["id"]]
    assert len(stored_files(storage_dir)) == 1


def test_leak_document_id_cannot_be_read_through_own_workspace(api: TestClient) -> None:
    """B uses A's document ID under B's *own* workspace path: must still be 404."""
    user_a, user_b = login(api), login(api)
    ws_a, ws_b = create_workspace(api, user_a), create_workspace(api, user_b)
    doc = upload(api, user_a, ws_a, "secret.txt", b"Salary bands for 2027.").json()
    chunk = api.get(docs_url(ws_a, f"/{doc['id']}/chunks"), headers=user_a).json()[0]

    suffixes = [("GET", ""), ("GET", "/chunks"), ("GET", f"/chunks/{chunk['id']}"), ("DELETE", "")]
    for method, suffix in suffixes:
        response = api.request(method, docs_url(ws_b, f"/{doc['id']}{suffix}"), headers=user_b)
        assert response.status_code == 404, (method, suffix)
        assert "Salary" not in response.text
    assert api.get(docs_url(ws_b), headers=user_b).json() == []

    # The same content in B's workspace is B's own document, not a duplicate of A's.
    own = upload(api, user_b, ws_b, "mine.txt", b"Salary bands for 2027.")
    assert own.status_code == 201
    assert own.json()["id"] != doc["id"]
    assert api.get(docs_url(ws_a, f"/{doc['id']}"), headers=user_a).status_code == 200


# --------------------------------------------------------------- database guarantees


async def _workspace_with_document(db: AsyncSession) -> tuple[Workspace, Document]:
    suffix = uuid.uuid4().hex[:8]
    user = User(google_sub=f"sub-{suffix}", email=f"doc-{suffix}@example.com")
    workspace = Workspace(name="DB test")
    db.add_all([user, workspace])
    await db.flush()
    document = Document(
        workspace_id=workspace.id,
        uploaded_by=user.id,
        filename="a.txt",
        media_type="text/plain",
        size_bytes=5,
        sha256="a" * 64,
        storage_key=f"{workspace.id}/{uuid.uuid4()}",
        status=DocumentStatus.READY,
    )
    db.add(document)
    await db.flush()
    return workspace, document


async def test_chunk_must_share_its_documents_workspace(db_session: AsyncSession) -> None:
    _, document = await _workspace_with_document(db_session)
    other = Workspace(name="Other")
    db_session.add(other)
    await db_session.flush()
    db_session.add(
        Chunk(
            workspace_id=other.id,  # wrong workspace for this document
            document_id=document.id,
            ordinal=0,
            text="x",
            char_count=1,
        )
    )
    with pytest.raises(IntegrityError, match="fk_chunks_document_id_documents"):
        await db_session.flush()


async def test_deleting_a_workspace_removes_its_documents_and_chunks(
    db_session: AsyncSession,
) -> None:
    workspace, document = await _workspace_with_document(db_session)
    db_session.add(
        Chunk(workspace_id=workspace.id, document_id=document.id, ordinal=0, text="x", char_count=1)
    )
    await db_session.flush()
    await db_session.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": workspace.id})
    for model in (Document, Chunk):
        count = await db_session.scalar(
            select(func.count()).select_from(model).where(model.workspace_id == workspace.id)
        )
        assert count == 0


async def test_unknown_document_status_is_rejected(db_session: AsyncSession) -> None:
    _, document = await _workspace_with_document(db_session)
    with pytest.raises(IntegrityError, match="document_status"):
        await db_session.execute(
            text("UPDATE documents SET status = 'bogus' WHERE id = :id"), {"id": document.id}
        )


# ------------------------------------------------------- restart during indexing (M8)


async def test_documents_left_ready_are_indexed_again_on_startup(
    api: TestClient, migrated_database: str, qdrant_url: str, db_engine: AsyncEngine
) -> None:
    user = login(api)
    ws = create_workspace(api, user)
    doc = upload(api, user, ws).json()
    # As if the server restarted before the background indexing finished.
    async with db_engine.begin() as conn:
        await conn.execute(
            update(Document).where(Document.id == doc["id"]).values(status=DocumentStatus.READY)
        )
    assert api.get(docs_url(ws, f"/{doc['id']}"), headers=user).json()["status"] == "ready"

    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        resume_indexing_on_startup=True,
        chunk_size_chars=500,
        chunk_overlap_chars=100,
    )
    with TestClient(create_app(settings, embedder=FakeEmbedder())) as restarted:
        status = "ready"
        for _ in range(100):
            status = restarted.get(docs_url(ws, f"/{doc['id']}"), headers=user).json()["status"]
            if status != "ready":
                break
            await asyncio.sleep(0.05)
    assert status == "indexed"
