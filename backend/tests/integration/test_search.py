"""Indexing, search, vector cleanup and cross-workspace isolation (PostgreSQL + Qdrant).

These use the fake embedder so they are fast; ``test_real_models_*`` runs the real fastembed
models once (downloaded into MODEL_CACHE_DIR on first use).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import DocumentStatus
from app.search.embeddings import FastEmbedder
from app.search.service import SearchMode
from app.search.vector_store import ChunkVectors, VectorMode, VectorStore
from tests.conftest import UNREACHABLE_QDRANT_URL, make_settings
from tests.fakes import FakeEmbedder
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.integration.test_documents import add_member, docs_url, upload
from tests.pdf_factory import make_pdf

pytestmark = pytest.mark.integration

HANDBOOK = make_pdf(
    [
        ["Welcome to Acme. This handbook explains how we work together every day."],
        [
            "Error code E4021 means the backup disk is full.",
            "Free space on the disk, then run the backup again.",
        ],
        ["Holiday policy: every employee gets twenty five days of paid leave per year."],
    ]
)
SECRET = b"# Secrets\n\nThe vault password for project falcon is tangerine-42.\n"
MARKDOWN = (
    b"# Onboarding\n\n## Laptops\n\nNew starters receive a laptop on day one from the IT desk.\n"
)


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def api(
    migrated_database: str, qdrant_url: str, tmp_path: Path, embedder: FakeEmbedder
) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
    )
    with TestClient(create_app(settings, embedder=embedder), raise_server_exceptions=False) as c:
        yield c


def search_url(workspace_id: str) -> str:
    return f"/api/v1/workspaces/{workspace_id}/search"


def search(
    api: TestClient, headers: dict[str, str], workspace_id: str, query: str, **body: object
) -> list[dict]:
    response = api.post(search_url(workspace_id), json={"query": query, **body}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["results"]


def vector_count(api: TestClient, workspace_id: str, document_id: str) -> int:
    store: VectorStore = api.app.state.vector_store
    return api.portal.call(store.count_document, uuid.UUID(workspace_id), uuid.UUID(document_id))


def owner_with_workspace(api: TestClient, name: str = "Search") -> tuple[dict[str, str], str]:
    owner = login(api, unique_email("owner"))
    return owner, create_workspace(api, owner, name)


def upload_indexed(
    api: TestClient,
    headers: dict[str, str],
    workspace_id: str,
    filename: str = "handbook.pdf",
    data: bytes = HANDBOOK,
) -> dict:
    response = upload(api, headers, workspace_id, filename=filename, data=data)
    assert response.status_code == 201, response.text
    document = api.get(docs_url(workspace_id, f"/{response.json()['id']}"), headers=headers).json()
    assert document["status"] == DocumentStatus.INDEXED, document
    return document


# ------------------------------------------------------------ checkpoint 1: "indexed"


def test_upload_is_indexed_in_the_background(api: TestClient) -> None:
    owner, ws = owner_with_workspace(api)
    response = upload(api, owner, ws, data=HANDBOOK)
    assert response.status_code == 201
    assert response.json()["status"] == DocumentStatus.READY  # indexing starts after the reply

    document = api.get(docs_url(ws, f"/{response.json()['id']}"), headers=owner).json()
    assert document["status"] == DocumentStatus.INDEXED
    assert document["error"] is None
    assert vector_count(api, ws, document["id"]) == document["chunk_count"] > 0


def test_failed_indexing_is_recorded_and_reindex_recovers(
    api: TestClient, embedder: FakeEmbedder
) -> None:
    owner, ws = owner_with_workspace(api)
    embedder.fail_next = 1
    doc_id = upload(api, owner, ws, data=HANDBOOK).json()["id"]

    failed = api.get(docs_url(ws, f"/{doc_id}"), headers=owner).json()
    assert failed["status"] == DocumentStatus.FAILED
    assert "reindex" in failed["error"]
    assert "simulated" not in failed["error"]  # internals stay in the logs
    assert search(api, owner, ws, "E4021") == []

    response = api.post(docs_url(ws, f"/{doc_id}/reindex"), headers=owner)
    assert response.status_code == 202
    document = api.get(docs_url(ws, f"/{doc_id}"), headers=owner).json()
    assert document["status"] == DocumentStatus.INDEXED
    assert document["error"] is None
    # Reindexing again does not duplicate points.
    api.post(docs_url(ws, f"/{doc_id}/reindex"), headers=owner)
    assert vector_count(api, ws, doc_id) == document["chunk_count"]


def test_qdrant_down_marks_the_document_failed(migrated_database: str, tmp_path: Path) -> None:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=UNREACHABLE_QDRANT_URL,
        storage_dir=str(tmp_path / "uploads"),
    )
    with TestClient(create_app(settings, embedder=FakeEmbedder())) as api:
        owner, ws = owner_with_workspace(api)
        doc_id = upload(api, owner, ws, data=HANDBOOK).json()["id"]
        document = api.get(docs_url(ws, f"/{doc_id}"), headers=owner).json()
        assert document["status"] == DocumentStatus.FAILED

        response = api.post(search_url(ws), json={"query": "backup"}, headers=owner)
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("application/problem+json")

        # Without the index the document cannot be fully deleted, so nothing is removed yet.
        assert api.delete(docs_url(ws, f"/{doc_id}"), headers=owner).status_code == 503
        assert api.get(docs_url(ws, f"/{doc_id}"), headers=owner).status_code == 200


# ---------------------------------------------- checkpoint 2: relevant chunks with pages


@pytest.mark.parametrize("mode", list(SearchMode))
def test_search_returns_the_relevant_chunk_with_its_page(api: TestClient, mode: SearchMode) -> None:
    owner, ws = owner_with_workspace(api)
    document = upload_indexed(api, owner, ws)
    upload_indexed(api, owner, ws, filename="onboarding.md", data=MARKDOWN)

    response = api.post(
        search_url(ws), json={"query": "what does error E4021 mean", "mode": mode}, headers=owner
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == mode
    top = body["results"][0]
    assert top["page"] == 2
    assert "E4021" in top["text"]
    assert top["document_id"] == document["id"]
    assert top["filename"] == "handbook.pdf"

    holiday = search(api, owner, ws, "how many days of paid leave", mode=mode)[0]
    assert holiday["page"] == 3

    laptop = search(api, owner, ws, "laptop on day one", mode=mode)[0]
    assert laptop["filename"] == "onboarding.md"
    assert laptop["page"] is None
    assert laptop["heading"] == "Onboarding > Laptops"


def test_top_k_limits_results_and_empty_workspace_returns_nothing(api: TestClient) -> None:
    owner, ws = owner_with_workspace(api)
    assert search(api, owner, ws, "anything") == []
    upload_indexed(api, owner, ws)
    assert len(search(api, owner, ws, "the disk", top_k=1)) == 1


def test_rerank_turned_off_falls_back_to_hybrid(
    migrated_database: str, qdrant_url: str, tmp_path: Path
) -> None:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        rerank_enabled=False,
    )
    with TestClient(create_app(settings, embedder=FakeEmbedder())) as api:
        owner, ws = owner_with_workspace(api)
        upload_indexed(api, owner, ws)
        response = api.post(
            search_url(ws), json={"query": "E4021", "mode": "hybrid_rerank"}, headers=owner
        )
        assert response.json()["mode"] == "hybrid"
        assert response.json()["results"][0]["page"] == 2


def test_search_rejects_bad_requests(api: TestClient) -> None:
    owner, ws = owner_with_workspace(api)
    for body in ({"query": "  "}, {"query": "x", "top_k": 100}, {"query": "x", "mode": "magic"}):
        assert api.post(search_url(ws), json=body, headers=owner).status_code == 422


def test_search_requires_login(api: TestClient) -> None:
    _, ws = owner_with_workspace(api)
    assert api.post(search_url(ws), json={"query": "x"}).status_code == 401


# -------------------------------------------------- checkpoint 3: leak tests (R3)


def test_leak_search_never_returns_another_workspaces_chunks(api: TestClient) -> None:
    alice, ws_a = owner_with_workspace(api, "A")
    bob, ws_b = owner_with_workspace(api, "B")
    decoy = b"# Notes\n\nProject falcon status meeting is on Monday.\n"
    upload_indexed(api, alice, ws_a, filename="secret.md", data=SECRET)
    upload_indexed(api, alice, ws_a)  # the same handbook in both workspaces
    upload_indexed(api, bob, ws_b, filename="notes.md", data=decoy)
    upload_indexed(api, bob, ws_b)

    a_chunks = {c["id"] for d in _docs(api, alice, ws_a) for c in _chunks(api, alice, ws_a, d)}
    b_chunks = {c["id"] for d in _docs(api, bob, ws_b) for c in _chunks(api, bob, ws_b, d)}
    assert a_chunks and b_chunks and not a_chunks & b_chunks

    for mode in SearchMode:
        for query in ("vault password project falcon tangerine-42", "error E4021 backup disk"):
            results = search(api, bob, ws_b, query, mode=mode, top_k=50)
            assert results, (mode, query)
            ids = {r["chunk_id"] for r in results}
            assert ids <= b_chunks, (mode, query)
            assert not ids & a_chunks
            assert "tangerine" not in str(results)
        # A sees its own secret.
        assert "tangerine-42" in search(api, alice, ws_a, "vault password", mode=mode)[0]["text"]


def test_leak_outsider_and_member_access_to_search(api: TestClient) -> None:
    alice, ws_a = owner_with_workspace(api, "A")
    upload_indexed(api, alice, ws_a)
    bob, ws_b = owner_with_workspace(api, "B")
    # An outsider gets the same 404 as for a workspace that does not exist.
    for target in (ws_a, str(uuid.uuid4())):
        response = api.post(search_url(target), json={"query": "E4021"}, headers=bob)
        assert response.status_code == 404
    # A member of A can search A.
    member = add_member(api, alice, ws_a)
    assert search(api, member, ws_a, "E4021")[0]["page"] == 2


def test_leak_vector_store_filters_even_with_another_workspaces_vectors(
    api: TestClient, embedder: FakeEmbedder
) -> None:
    """Querying with A's exact chunk vectors from B still returns nothing of A."""
    alice, ws_a = owner_with_workspace(api, "A")
    _, ws_b = owner_with_workspace(api, "B")
    upload_indexed(api, alice, ws_a)
    store: VectorStore = api.app.state.vector_store
    text = "Error code E4021 means the backup disk is full."
    for mode in VectorMode:
        hits = api.portal.call(_store_search, store, uuid.UUID(ws_b), mode, embedder, text)
        assert hits == [], mode


def test_leak_mislabelled_vector_is_dropped_by_the_database_filter(
    api: TestClient, embedder: FakeEmbedder
) -> None:
    """Defence in depth: a point carrying B's workspace but A's chunk ID never shows A's text."""
    alice, ws_a = owner_with_workspace(api, "A")
    bob, ws_b = owner_with_workspace(api, "B")
    document = upload_indexed(api, alice, ws_a, filename="secret.md", data=SECRET)
    chunk = _chunks(api, alice, ws_a, document["id"])[0]
    store: VectorStore = api.app.state.vector_store
    text = chunk["text"]
    poisoned = ChunkVectors(
        chunk_id=uuid.UUID(chunk["id"]),
        dense=embedder.embed_documents([text])[0],
        sparse=embedder.sparse_documents([text])[0],
    )
    api.portal.call(store.upsert, uuid.UUID(ws_b), uuid.UUID(document["id"]), [poisoned])

    for mode in SearchMode:
        assert search(api, bob, ws_b, "vault password tangerine-42", mode=mode) == [], mode


async def _store_search(
    store: VectorStore, ws: uuid.UUID, mode: VectorMode, embedder: FakeEmbedder, text: str
) -> list:
    return await store.search(
        ws,
        mode,
        dense=embedder.embed_documents([text])[0],
        sparse=embedder.sparse_documents([text])[0],
        limit=50,
    )


# ------------------------------------------- checkpoint 4: delete removes the vectors


def test_delete_removes_the_vectors(api: TestClient) -> None:
    owner, ws = owner_with_workspace(api)
    document = upload_indexed(api, owner, ws)
    other = upload_indexed(api, owner, ws, filename="onboarding.md", data=MARKDOWN)
    assert vector_count(api, ws, document["id"]) > 0

    assert api.delete(docs_url(ws, f"/{document['id']}"), headers=owner).status_code == 204
    assert vector_count(api, ws, document["id"]) == 0
    assert vector_count(api, ws, other["id"]) == other["chunk_count"]  # others untouched
    for mode in SearchMode:
        results = search(api, owner, ws, "error E4021 backup disk", mode=mode)
        assert all(r["document_id"] != document["id"] for r in results)


def test_indexing_a_deleted_document_leaves_no_vectors(api: TestClient) -> None:
    owner, ws = owner_with_workspace(api)
    document = upload_indexed(api, owner, ws)
    assert api.delete(docs_url(ws, f"/{document['id']}"), headers=owner).status_code == 204
    # A late indexing run (e.g. a retry that was already queued) must not resurrect vectors.
    indexer = api.app.state.indexer
    api.portal.call(indexer.index_document, uuid.UUID(ws), uuid.UUID(document["id"]))
    assert vector_count(api, ws, document["id"]) == 0


# ------------------------------------------------------------------- real models


def test_real_models_index_and_search(
    migrated_database: str, qdrant_url: str, tmp_path: Path
) -> None:
    """The real fastembed models end to end: meaning, exact codes and reranking."""
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
    )
    with TestClient(create_app(settings, embedder=FastEmbedder(settings))) as api:
        owner, ws = owner_with_workspace(api)
        upload_indexed(api, owner, ws)
        # Paraphrase with no shared keywords: only meaning can find it.
        dense = search(api, owner, ws, "vacation allowance for staff", mode="dense")
        assert dense[0]["page"] == 3
        # An exact code: BM25's strength.
        assert search(api, owner, ws, "E4021", mode="bm25")[0]["page"] == 2
        for mode in ("hybrid", "hybrid_rerank"):
            assert (
                search(api, owner, ws, "what to do when the backup disk is full", mode=mode)[0][
                    "page"
                ]
                == 2
            )


# ---------------------------------------------------------------------------- helpers


def _docs(api: TestClient, headers: dict[str, str], ws: str) -> list[str]:
    return [d["id"] for d in api.get(docs_url(ws), headers=headers).json()]


def _chunks(api: TestClient, headers: dict[str, str], ws: str, doc_id: str) -> list[dict]:
    return api.get(docs_url(ws, f"/{doc_id}/chunks"), headers=headers).json()


# ------------------------------------------------------- Office uploads (M8, step 11)


def test_office_files_are_indexed_searchable_and_isolated(api: TestClient) -> None:
    from tests.office_factory import SAMPLE_XLSX_ROWS, make_docx, make_pptx, make_xlsx

    owner, ws = owner_with_workspace(api)
    files = {
        "policy.docx": make_docx(
            [("h1", "Leave"), ("p", "Staff receive a quokka bonus after five years.")]
        ),
        "plan.pptx": make_pptx([{"title": "Roadmap", "bullets": ["Launch the zanzibar portal"]}]),
        "people.xlsx": make_xlsx({"People": SAMPLE_XLSX_ROWS}),
    }
    docs = {
        name: upload_indexed(api, owner, ws, filename=name, data=data)
        for name, data in files.items()
    }
    assert docs["plan.pptx"]["page_count"] == 1

    hit = search(api, owner, ws, "quokka bonus", mode="bm25")[0]
    assert (hit["filename"], hit["heading"]) == ("policy.docx", "Leave")
    hit = search(api, owner, ws, "zanzibar portal", mode="bm25")[0]
    assert (hit["filename"], hit["page"], hit["heading"]) == ("plan.pptx", 1, "Roadmap")
    hit = search(api, owner, ws, "Ravi Security", mode="bm25")[0]
    assert (hit["filename"], hit["heading"]) == ("people.xlsx", "People")

    # Another workspace sees none of it.
    outsider, other = owner_with_workspace(api, "Other")
    assert search(api, outsider, other, "quokka zanzibar Ravi", mode="bm25") == []
    for doc in docs.values():
        assert api.get(docs_url(ws, f"/{doc['id']}"), headers=outsider).status_code == 404


def test_legacy_office_upload_is_refused_with_advice(api: TestClient) -> None:
    owner, ws = owner_with_workspace(api)
    response = upload(api, owner, ws, filename="old.doc", data=b"\xd0\xcf\x11\xe0" + b"\0" * 64)
    assert response.status_code == 415
    assert "save it as .docx" in response.json()["detail"]
