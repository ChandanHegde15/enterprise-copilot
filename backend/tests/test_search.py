"""Vector store, settings and request validation for search (no services needed).

The vector store runs against Qdrant's in-memory mode, which uses the same query API as the
server. The integration tests repeat the important cases against a real Qdrant.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from pydantic import ValidationError
from qdrant_client import AsyncQdrantClient

from app.api.search import SearchRequest
from app.core.config import DEFAULT_MODEL_CACHE_DIR
from app.search.embeddings import FastEmbedder
from app.search.service import SearchMode
from app.search.vector_store import ChunkVectors, VectorMode, VectorStore
from tests.conftest import make_production_settings, make_settings
from tests.fakes import DENSE_SIZE, FakeEmbedder

# The in-memory mode warns that payload indexes have no effect there; the server uses them.
pytestmark = pytest.mark.filterwarnings("ignore:Payload indexes have no effect:UserWarning")

embedder = FakeEmbedder()


@pytest.fixture
async def store() -> AsyncIterator[VectorStore]:
    vector_store = VectorStore(AsyncQdrantClient(location=":memory:"), "test", DENSE_SIZE)
    try:
        yield vector_store
    finally:
        await vector_store.close()


def vectors(texts: dict[uuid.UUID, str]) -> list[ChunkVectors]:
    ids, bodies = list(texts), list(texts.values())
    return [
        ChunkVectors(chunk_id=i, dense=d, sparse=s)
        for i, d, s in zip(
            ids, embedder.embed_documents(bodies), embedder.sparse_documents(bodies), strict=True
        )
    ]


async def search(store: VectorStore, workspace_id: uuid.UUID, mode: VectorMode, query: str):
    return await store.search(
        workspace_id,
        mode,
        dense=embedder.embed_query(query),
        sparse=embedder.sparse_query(query),
        limit=10,
    )


async def test_every_mode_finds_the_matching_chunk(store: VectorStore) -> None:
    ws, doc = uuid.uuid4(), uuid.uuid4()
    target, other = uuid.uuid4(), uuid.uuid4()
    await store.upsert(
        ws,
        doc,
        vectors({target: "error code E4021 means the disk is full", other: "lunch is at noon"}),
    )
    for mode in VectorMode:
        hits = await search(store, ws, mode, "what does E4021 mean")
        assert hits[0].chunk_id == target, mode


async def test_search_is_scoped_to_one_workspace(store: VectorStore) -> None:
    ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
    a_chunk, b_chunk = uuid.uuid4(), uuid.uuid4()
    text = "the secret launch code is pineapple"
    await store.upsert(ws_a, uuid.uuid4(), vectors({a_chunk: text}))
    await store.upsert(ws_b, uuid.uuid4(), vectors({b_chunk: "holiday policy"}))
    for mode in VectorMode:
        hits = await search(store, ws_b, mode, text)  # A's exact text, searched from B
        assert {h.chunk_id for h in hits} <= {b_chunk}, mode
        assert a_chunk not in {h.chunk_id for h in hits}


async def test_bm25_query_with_no_words_returns_nothing(store: VectorStore) -> None:
    ws = uuid.uuid4()
    await store.upsert(ws, uuid.uuid4(), vectors({uuid.uuid4(): "some text"}))
    assert await search(store, ws, VectorMode.BM25, "?!") == []
    # Hybrid still works from the dense side alone.
    assert len(await search(store, ws, VectorMode.HYBRID, "?!")) == 1


async def test_delete_document_removes_only_its_points(store: VectorStore) -> None:
    ws = uuid.uuid4()
    doc_1, doc_2 = uuid.uuid4(), uuid.uuid4()
    await store.upsert(ws, doc_1, vectors({uuid.uuid4(): "one", uuid.uuid4(): "two"}))
    await store.upsert(ws, doc_2, vectors({uuid.uuid4(): "three"}))
    assert await store.count_document(ws, doc_1) == 2
    await store.delete_document(ws, doc_1)
    await store.delete_document(ws, doc_1)  # deleting nothing is fine
    assert await store.count_document(ws, doc_1) == 0
    assert await store.count_document(ws, doc_2) == 1


async def test_delete_needs_the_right_workspace(store: VectorStore) -> None:
    ws, doc = uuid.uuid4(), uuid.uuid4()
    await store.upsert(ws, doc, vectors({uuid.uuid4(): "kept"}))
    await store.delete_document(uuid.uuid4(), doc)  # same document ID, other workspace
    assert await store.count_document(ws, doc) == 1


async def test_upsert_is_idempotent(store: VectorStore) -> None:
    ws, doc, chunk = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await store.upsert(ws, doc, vectors({chunk: "same"}))
    await store.upsert(ws, doc, vectors({chunk: "same"}))
    assert await store.count_document(ws, doc) == 1


async def test_existing_collection_with_another_size_is_refused() -> None:
    client = AsyncQdrantClient(location=":memory:")
    try:
        await VectorStore(client, "c", 8).ensure_collection()
        with pytest.raises(RuntimeError, match="dense size 8"):
            await VectorStore(client, "c", 16).ensure_collection()
    finally:
        await client.close()


# ------------------------------------------------------------------------------- settings


def test_model_cache_defaults_to_the_repository_cache_folder() -> None:
    assert DEFAULT_MODEL_CACHE_DIR.parts[-2:] == (".cache", "models")
    assert make_settings().model_cache_dir == str(DEFAULT_MODEL_CACHE_DIR)


def test_production_requires_explicit_qdrant_url() -> None:
    with pytest.raises(ValidationError, match="QDRANT_URL"):
        make_production_settings(qdrant_url="http://127.0.0.1:6333")


def test_collection_name_is_restricted() -> None:
    with pytest.raises(ValidationError):
        make_settings(qdrant_collection="../etc")


def test_unknown_dense_model_is_reported() -> None:
    with pytest.raises(ValueError, match="DENSE_MODEL"):
        _ = FastEmbedder(make_settings(dense_model="someone/unknown")).dense_size


# ------------------------------------------------------------------------- request body


def test_search_request_defaults_and_trimming() -> None:
    body = SearchRequest(query="  leave policy  ")
    assert body.query == "leave policy"
    assert body.mode is SearchMode.HYBRID
    assert body.top_k == 10


@pytest.mark.parametrize(
    "payload",
    [
        {"query": ""},
        {"query": "   "},
        {"query": "x" * 1001},
        {"query": "ok", "top_k": 0},
        {"query": "ok", "top_k": 51},
        {"query": "ok", "mode": "semantic"},
    ],
)
def test_search_request_rejects_bad_input(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SearchRequest.model_validate(payload)
