"""Qdrant access: one collection, one point per chunk, always scoped to a workspace.

Each point holds two named vectors, ``dense`` (meaning) and ``bm25`` (keywords, IDF applied by
Qdrant), and only IDs as payload: ``workspace_id`` and ``document_id``. Text, pages and headings
stay in PostgreSQL, the system of record.

Tenant isolation (requirement R3): every read and delete takes ``workspace_id`` as a required
argument and always sends it as a filter. No method can search across workspaces.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from qdrant_client import AsyncQdrantClient, models

from app.core.config import Settings
from app.search.embeddings import SparseVector

DENSE = "dense"
BM25 = "bm25"


class VectorMode(StrEnum):
    DENSE = "dense"
    BM25 = "bm25"
    HYBRID = "hybrid"  # dense + BM25, fused with Reciprocal Rank Fusion


@dataclass(frozen=True, slots=True)
class ChunkVectors:
    chunk_id: uuid.UUID
    dense: list[float]
    sparse: SparseVector


@dataclass(frozen=True, slots=True)
class VectorHit:
    chunk_id: uuid.UUID
    score: float


def _workspace_filter(workspace_id: uuid.UUID) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key="workspace_id", match=models.MatchValue(value=str(workspace_id))
            )
        ]
    )


def _document_filter(workspace_id: uuid.UUID, document_id: uuid.UUID) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key="workspace_id", match=models.MatchValue(value=str(workspace_id))
            ),
            models.FieldCondition(
                key="document_id", match=models.MatchValue(value=str(document_id))
            ),
        ]
    )


def _sparse(vector: SparseVector) -> models.SparseVector:
    return models.SparseVector(indices=vector.indices, values=vector.values)


class VectorStore:
    def __init__(self, client: AsyncQdrantClient, collection: str, dense_size: int) -> None:
        self.client = client
        self.collection = collection
        self.dense_size = dense_size
        self._ready = False
        self._ready_lock = asyncio.Lock()

    @classmethod
    def from_settings(cls, settings: Settings, dense_size: int) -> VectorStore:
        client = AsyncQdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key.get_secret_value() or None,
            timeout=settings.qdrant_timeout_s,
            # The version check is a blocking request at construction; startup must not wait.
            check_compatibility=False,
        )
        return cls(client, settings.qdrant_collection, dense_size)

    async def close(self) -> None:
        await self.client.close()

    async def ensure_collection(self) -> None:
        """Create the collection and its payload indexes if they do not exist yet."""
        if self._ready:
            return
        async with self._ready_lock:
            if self._ready:
                return
            if not await self.client.collection_exists(self.collection):
                try:
                    await self.client.create_collection(
                        self.collection,
                        vectors_config={
                            DENSE: models.VectorParams(
                                size=self.dense_size, distance=models.Distance.COSINE
                            )
                        },
                        sparse_vectors_config={
                            BM25: models.SparseVectorParams(modifier=models.Modifier.IDF)
                        },
                    )
                except Exception:
                    # Another process may have created it at the same moment.
                    if not await self.client.collection_exists(self.collection):
                        raise
            else:
                await self._check_dense_size()
            # Tenant index: Qdrant keeps each workspace's points together and filters fast.
            await self.client.create_payload_index(
                self.collection,
                "workspace_id",
                field_schema=models.KeywordIndexParams(
                    type=models.KeywordIndexType.KEYWORD, is_tenant=True
                ),
            )
            await self.client.create_payload_index(
                self.collection, "document_id", field_schema=models.PayloadSchemaType.KEYWORD
            )
            self._ready = True

    async def _check_dense_size(self) -> None:
        info = await self.client.get_collection(self.collection)
        vectors = info.config.params.vectors
        size = vectors[DENSE].size if isinstance(vectors, dict) and DENSE in vectors else None
        if size != self.dense_size:
            raise RuntimeError(
                f"Qdrant collection '{self.collection}' has dense size {size}, the model needs "
                f"{self.dense_size}. Use another QDRANT_COLLECTION or recreate it."
            )

    async def upsert(
        self, workspace_id: uuid.UUID, document_id: uuid.UUID, vectors: Sequence[ChunkVectors]
    ) -> None:
        await self.ensure_collection()
        if not vectors:
            return
        payload = {"workspace_id": str(workspace_id), "document_id": str(document_id)}
        await self.client.upsert(
            self.collection,
            points=[
                models.PointStruct(
                    id=str(v.chunk_id),
                    vector={DENSE: v.dense, BM25: _sparse(v.sparse)},
                    payload=payload,
                )
                for v in vectors
            ],
            wait=True,
        )

    async def delete_document(self, workspace_id: uuid.UUID, document_id: uuid.UUID) -> None:
        """Remove every point of the document. Deleting nothing is not an error."""
        await self.ensure_collection()
        await self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(
                filter=_document_filter(workspace_id, document_id)
            ),
            wait=True,
        )

    async def delete_workspace(self, workspace_id: uuid.UUID) -> None:
        """Remove every point of the workspace (deleting a workspace, Module 12)."""
        await self.ensure_collection()
        await self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=_workspace_filter(workspace_id)),
            wait=True,
        )

    async def count_workspace(self, workspace_id: uuid.UUID) -> int:
        await self.ensure_collection()
        result = await self.client.count(
            self.collection, count_filter=_workspace_filter(workspace_id), exact=True
        )
        return result.count

    async def count_document(self, workspace_id: uuid.UUID, document_id: uuid.UUID) -> int:
        await self.ensure_collection()
        result = await self.client.count(
            self.collection, count_filter=_document_filter(workspace_id, document_id), exact=True
        )
        return result.count

    async def search(
        self,
        workspace_id: uuid.UUID,
        mode: VectorMode,
        *,
        dense: list[float] | None,
        sparse: SparseVector | None,
        limit: int,
    ) -> list[VectorHit]:
        """The best chunks of one workspace for the query vectors, best first."""
        await self.ensure_collection()
        tenant = _workspace_filter(workspace_id)
        if mode is VectorMode.DENSE:
            if dense is None:
                raise ValueError("dense search needs a dense vector")
            response = await self.client.query_points(
                self.collection, query=dense, using=DENSE, query_filter=tenant, limit=limit
            )
        elif mode is VectorMode.BM25:
            if sparse is None:
                raise ValueError("BM25 search needs a sparse vector")
            if not sparse.indices:
                return []  # no known words in the query
            response = await self.client.query_points(
                self.collection,
                query=_sparse(sparse),
                using=BM25,
                query_filter=tenant,
                limit=limit,
            )
        else:
            if dense is None or sparse is None:
                raise ValueError("hybrid search needs dense and sparse vectors")
            # Each branch fetches more than needed so fusion has enough candidates. The tenant
            # filter is applied inside every branch and again on the fused result.
            fetch = max(limit * 2, 20)
            prefetch = [models.Prefetch(query=dense, using=DENSE, filter=tenant, limit=fetch)]
            if sparse.indices:
                prefetch.append(
                    models.Prefetch(query=_sparse(sparse), using=BM25, filter=tenant, limit=fetch)
                )
            response = await self.client.query_points(
                self.collection,
                prefetch=prefetch,
                query=models.FusionQuery(fusion=models.Fusion.RRF),
                query_filter=tenant,
                limit=limit,
            )
        return [VectorHit(chunk_id=uuid.UUID(str(p.id)), score=p.score) for p in response.points]

    async def ping(self) -> None:
        await self.client.get_collections()
