"""Search over one workspace's chunks in four modes (requirement R7).

- ``dense``: meaning (bge-small embeddings, cosine).
- ``bm25``: exact words such as error codes and names.
- ``hybrid``: both, fused with Reciprocal Rank Fusion.
- ``hybrid_rerank``: hybrid candidates re-scored by a cross-encoder.

Qdrant returns chunk IDs only. They are joined back to PostgreSQL with the workspace filter
applied again, so even a wrong vector payload could not surface another workspace's text.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, replace
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Chunk, Document
from app.search.embeddings import Embedder
from app.search.vector_store import VectorMode, VectorStore


class SearchMode(StrEnum):
    DENSE = "dense"
    BM25 = "bm25"
    HYBRID = "hybrid"
    HYBRID_RERANK = "hybrid_rerank"


@dataclass(frozen=True, slots=True)
class SearchHit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    ordinal: int
    page: int | None
    heading: str | None
    text: str
    score: float


@dataclass(frozen=True, slots=True)
class SearchResult:
    mode: SearchMode  # the mode actually used (reranking may be turned off)
    hits: list[SearchHit]


async def search(
    db: AsyncSession,
    embedder: Embedder,
    store: VectorStore,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    query: str,
    mode: SearchMode,
    top_k: int,
) -> SearchResult:
    if mode is SearchMode.HYBRID_RERANK and not settings.rerank_enabled:
        mode = SearchMode.HYBRID
    rerank = mode is SearchMode.HYBRID_RERANK
    vector_mode = VectorMode.HYBRID if rerank else VectorMode(mode.value)

    dense = sparse = None
    if vector_mode in (VectorMode.DENSE, VectorMode.HYBRID):
        dense = await asyncio.to_thread(embedder.embed_query, query)
    if vector_mode in (VectorMode.BM25, VectorMode.HYBRID):
        sparse = await asyncio.to_thread(embedder.sparse_query, query)

    limit = max(top_k, settings.rerank_candidates) if rerank else top_k
    vector_hits = await store.search(
        workspace_id, vector_mode, dense=dense, sparse=sparse, limit=limit
    )
    hits = await _load_hits(db, workspace_id, [(h.chunk_id, h.score) for h in vector_hits])

    if rerank and hits:
        texts = [f"{h.heading}\n{h.text}" if h.heading else h.text for h in hits]
        scores = await asyncio.to_thread(embedder.rerank, query, texts)
        hits = [
            replace(h, score=s)
            for h, s in sorted(zip(hits, scores, strict=True), key=lambda p: p[1], reverse=True)
        ]
    return SearchResult(mode=mode, hits=hits[:top_k])


async def best_dense_score(
    embedder: Embedder, store: VectorStore, *, workspace_id: uuid.UUID, query: str
) -> float | None:
    """Cosine similarity between the query and the workspace's closest passage.

    Hybrid (RRF) scores only reflect rank, so evidence strength is measured here instead;
    ``None`` means the workspace has nothing indexed.
    """
    dense = await asyncio.to_thread(embedder.embed_query, query)
    hits = await store.search(workspace_id, VectorMode.DENSE, dense=dense, sparse=None, limit=1)
    return hits[0].score if hits else None


async def _load_hits(
    db: AsyncSession, workspace_id: uuid.UUID, ranked: list[tuple[uuid.UUID, float]]
) -> list[SearchHit]:
    """Chunks for the ranked IDs, in rank order; IDs outside the workspace are dropped."""
    if not ranked:
        return []
    rows = await db.execute(
        select(Chunk, Document.filename)
        .join(
            Document,
            (Document.id == Chunk.document_id) & (Document.workspace_id == Chunk.workspace_id),
        )
        .where(Chunk.workspace_id == workspace_id, Chunk.id.in_([cid for cid, _ in ranked]))
    )
    by_id = {chunk.id: (chunk, filename) for chunk, filename in rows.tuples()}
    hits = []
    for chunk_id, score in ranked:
        found = by_id.get(chunk_id)
        if found is None:
            continue  # deleted since it was indexed
        chunk, filename = found
        hits.append(
            SearchHit(
                chunk_id=chunk.id,
                document_id=chunk.document_id,
                filename=filename,
                ordinal=chunk.ordinal,
                page=chunk.page,
                heading=chunk.heading,
                text=chunk.text,
                score=score,
            )
        )
    return hits
