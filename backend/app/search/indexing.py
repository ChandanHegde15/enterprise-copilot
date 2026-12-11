"""Background indexing: embed a document's chunks and store them in Qdrant.

Status flow: ``ready`` (chunked) → ``indexed`` (searchable), or ``failed`` with a short reason.
Indexing is safe to repeat: it first removes the document's old points, and point IDs are the
chunk IDs, so a retry never duplicates anything.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.memory import peak_rss_mb
from app.models import Chunk, Document, DocumentStatus
from app.search.embeddings import Embedder
from app.search.vector_store import ChunkVectors, VectorStore

logger = logging.getLogger(__name__)

FAILED_MESSAGE = "Indexing failed. Try again with POST .../reindex."


class Indexer:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        store: VectorStore,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.embedder = embedder
        self.store = store
        self.settings = settings
        # One document at a time per process: embedding is CPU- and memory-heavy, and the
        # production server is small (FINAL_PLAN.md §7).
        self._slot = asyncio.Semaphore(1)

    async def index_document(self, workspace_id: uuid.UUID, document_id: uuid.UUID) -> None:
        """Index one document; never raises (the outcome is recorded on the document)."""
        async with self._slot:
            started = time.perf_counter()
            log_extra = {"workspace_id": str(workspace_id), "document_id": str(document_id)}
            try:
                count = await self._index(workspace_id, document_id)
            except Exception:
                logger.exception("indexing failed", extra=log_extra)
                await self._set_status(workspace_id, document_id, DocumentStatus.FAILED)
                return
            if count is None:
                logger.info("indexing skipped: document is gone", extra=log_extra)
                return
            logger.info(
                "document indexed",
                extra={
                    **log_extra,
                    "chunks": count,
                    "duration_ms": round((time.perf_counter() - started) * 1000),
                    "peak_rss_mb": peak_rss_mb(),
                },
            )

    async def resume_unfinished(self) -> int:
        """Index every document left in ``ready``: indexing runs in the background, so a
        restart (a deploy, or the server running out of memory) can interrupt it. Returns how
        many documents were queued; never raises."""
        try:
            async with self.session_factory() as db:
                pending = (
                    await db.execute(
                        select(Document.workspace_id, Document.id)
                        .where(Document.status == DocumentStatus.READY)
                        .order_by(Document.created_at)
                    )
                ).all()
        except Exception:
            logger.exception("could not look for unfinished documents")
            return 0
        if pending:
            logger.info("resuming indexing", extra={"documents": len(pending)})
        for workspace_id, document_id in pending:
            await self.index_document(workspace_id, document_id)
        return len(pending)

    async def _index(self, workspace_id: uuid.UUID, document_id: uuid.UUID) -> int | None:
        async with self.session_factory() as db:
            chunks = (
                await db.execute(
                    select(Chunk.id, Chunk.text, Chunk.heading)
                    .where(Chunk.workspace_id == workspace_id, Chunk.document_id == document_id)
                    .order_by(Chunk.ordinal)
                )
            ).all()
            exists = await db.scalar(
                select(Document.id).where(
                    Document.id == document_id, Document.workspace_id == workspace_id
                )
            )
        if exists is None:
            return None

        await self.store.delete_document(workspace_id, document_id)
        batch = self.settings.embed_batch_size
        for start in range(0, len(chunks), batch):
            part = chunks[start : start + batch]
            # The heading path gives each passage its context ("Policies > Leave").
            texts = [f"{c.heading}\n{c.text}" if c.heading else c.text for c in part]
            dense = await asyncio.to_thread(self.embedder.embed_documents, texts)
            sparse = await asyncio.to_thread(self.embedder.sparse_documents, texts)
            await self.store.upsert(
                workspace_id,
                document_id,
                [
                    ChunkVectors(chunk_id=c.id, dense=d, sparse=s)
                    for c, d, s in zip(part, dense, sparse, strict=True)
                ],
            )

        updated = await self._set_status(workspace_id, document_id, DocumentStatus.INDEXED)
        if not updated:
            # Deleted while we were indexing: do not leave its vectors behind.
            await self.store.delete_document(workspace_id, document_id)
            return None
        return len(chunks)

    async def _set_status(
        self, workspace_id: uuid.UUID, document_id: uuid.UUID, status: DocumentStatus
    ) -> bool:
        try:
            async with self.session_factory() as db:
                result = await db.execute(
                    update(Document)
                    .where(Document.id == document_id, Document.workspace_id == workspace_id)
                    .values(
                        status=status,
                        error=FAILED_MESSAGE if status is DocumentStatus.FAILED else None,
                    )
                )
                await db.commit()
                return result.rowcount > 0
        except Exception:
            logger.exception(
                "could not record indexing status",
                extra={"document_id": str(document_id), "status": status.value},
            )
            return False
