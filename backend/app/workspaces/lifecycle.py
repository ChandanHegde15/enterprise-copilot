"""Deleting a workspace everywhere (Module 12).

Deleting is two steps. First the workspace is marked deleted (``deleted_at``): from that moment
it is hidden from every member, every route answers 404 for it, and it no longer counts against
the owner's quota. Then its data is purged: stored files, vectors, and the rows (everything in
PostgreSQL cascades from the workspace row). The purge runs right away; if a step fails (for
example the vector store is down), the background upkeep repeats it until it succeeds, so
nothing is left behind.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, Workspace
from app.search.vector_store import VectorStore
from app.storage import Storage

logger = logging.getLogger(__name__)


async def purge_workspace(
    db: AsyncSession, storage: Storage, store: VectorStore, workspace_id: uuid.UUID
) -> int:
    """Remove a deleted workspace's files, vectors and rows; commits. Returns the number of
    documents removed. Raises if a step fails (the workspace row is then kept, still marked
    deleted, so the purge can be repeated)."""
    keys = list(
        await db.scalars(select(Document.storage_key).where(Document.workspace_id == workspace_id))
    )
    for key in keys:
        await storage.delete(key)
    await store.delete_workspace(workspace_id)
    await db.execute(
        delete(Workspace).where(Workspace.id == workspace_id, Workspace.deleted_at.is_not(None))
    )
    await db.commit()
    # Again after the rows are gone, for an indexing run that was still writing (best effort;
    # search ignores vectors without a chunk row anyway).
    try:
        await store.delete_workspace(workspace_id)
    except Exception:
        logger.warning("second vector delete failed", extra={"workspace_id": str(workspace_id)})
    logger.info(
        "workspace purged", extra={"workspace_id": str(workspace_id), "documents": len(keys)}
    )
    return len(keys)
