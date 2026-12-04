"""Creating a document's chunks and removing a document everywhere (requirements R6, R11).

Shared by uploads (``app/api/documents.py``) and repository syncs (``app/connectors/sync.py``)
so both follow exactly the same rules.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.ingestion.chunking import ChunkDraft, chunk_sections
from app.ingestion.extract import Extracted, extract
from app.models import Chunk, Document
from app.search.vector_store import VectorStore
from app.storage import Storage

logger = logging.getLogger(__name__)


async def extract_chunks(
    media_type: str, data: bytes, settings: Settings
) -> tuple[Extracted, list[ChunkDraft]]:
    """Text sections and chunk drafts of a file. Raises ``AppError`` for unusable files."""
    # pypdf is CPU-bound: keep it off the event loop.
    extracted = await run_in_threadpool(
        extract, media_type, data, max_pdf_pages=settings.max_pdf_pages
    )
    drafts = chunk_sections(
        extracted.sections, size=settings.chunk_size_chars, overlap=settings.chunk_overlap_chars
    )
    return extracted, drafts


def chunk_rows(
    workspace_id: uuid.UUID, document_id: uuid.UUID, drafts: list[ChunkDraft]
) -> list[Chunk]:
    return [
        Chunk(
            workspace_id=workspace_id,
            document_id=document_id,
            ordinal=draft.ordinal,
            text=draft.text,
            page=draft.page,
            heading=draft.heading,
            char_count=len(draft.text),
        )
        for draft in drafts
    ]


async def purge_document(
    db: AsyncSession,
    storage: Storage,
    store: VectorStore,
    *,
    workspace_id: uuid.UUID,
    document_id: uuid.UUID,
    storage_key: str,
) -> None:
    """Delete the stored file, the vectors, then the rows (chunks cascade), and commit.

    If a step fails the row is still there, so repeating the delete finishes the job; nothing
    is ever orphaned.
    """
    await storage.delete(storage_key)
    await _delete_vectors(store, workspace_id, document_id)
    await db.execute(
        delete(Document).where(Document.id == document_id, Document.workspace_id == workspace_id)
    )
    await db.commit()
    # Again after the rows are gone: an indexing run that was still writing when the first
    # delete ran has now either finished (removed here) or will see the row missing and clean
    # up itself. Best effort; search ignores vectors without a chunk row anyway.
    try:
        await store.delete_document(workspace_id, document_id)
    except Exception:
        logger.warning("second vector delete failed", extra={"document_id": str(document_id)})


async def _delete_vectors(
    store: VectorStore, workspace_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    try:
        await store.delete_document(workspace_id, document_id)
    except Exception as exc:
        logger.exception("vector delete failed", extra={"document_id": str(document_id)})
        raise ServiceUnavailableError(
            "The search index is unavailable, so the document was not deleted. Try again."
        ) from exc
