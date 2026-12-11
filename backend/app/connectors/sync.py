"""Keep a source's documents equal to its repository at one commit (requirement R6).

The repository tree lists every file with its git blob SHA, and each synced document stores
the blob SHA it was built from. Comparing the two gives the exact change set:

- **added**: matches the include globs, no document yet → download, chunk, index;
- **changed**: blob SHA differs → download, replace the chunks, index again (same document);
- **removed**: a document whose path is gone (or no longer matches) → file, vectors and rows
  are deleted, so it disappears from search;
- **unchanged**: same blob SHA → nothing is downloaded or embedded.

Each file is committed on its own, so a sync that stops half-way is resumed by the next one.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import limits
from app.connectors.github import (
    GitHubClient,
    GitHubError,
    RepoFile,
    git_blob_sha,
    glob_regex,
    matches_any,
    media_type_for,
)
from app.core.config import Settings
from app.core.errors import AppError, PayloadTooLargeError
from app.ingestion.extract import PLAIN_TEXT
from app.ingestion.lifecycle import chunk_rows, extract_chunks, purge_document
from app.models import Chunk, Document, DocumentStatus, Source, SourceStatus
from app.search.indexing import Indexer
from app.search.vector_store import VectorStore
from app.storage import Storage, document_key

logger = logging.getLogger(__name__)

FAILED_MESSAGE = "The sync failed. Try again with POST .../sync."
MAX_LISTED_PATHS = 100  # per list in the stored summary; the counts are always exact
MAX_PATH_CHARS = 1024


def display_name(path: str) -> str:
    """The document's filename: the repository path (shortened from the left if needed)."""
    return path if len(path) <= 255 else "…" + path[-254:]


class _Budget:
    """How many more passages a sync may add; a file that does not fit is skipped."""

    def __init__(self, room: int) -> None:
        self.room = room

    def take(self, chunks: int) -> None:
        if chunks > self.room:
            raise PayloadTooLargeError(
                "over the passage quota of the workspace owner (or the demo is full)"
            )
        self.room -= chunks


class SourceSyncer:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        github: GitHubClient,
        storage: Storage,
        store: VectorStore,
        indexer: Indexer,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.github = github
        self.storage = storage
        self.store = store
        self.indexer = indexer
        self.settings = settings
        # One sync at a time per process (downloads and embedding are heavy on a small server).
        self._slot = asyncio.Semaphore(1)

    async def sync_source(self, workspace_id: uuid.UUID, source_id: uuid.UUID) -> None:
        """Sync one source; never raises (the outcome is recorded on the source)."""
        log_extra = {"workspace_id": str(workspace_id), "source_id": str(source_id)}
        async with self._slot:
            started = time.perf_counter()
            try:
                summary = await self._sync(workspace_id, source_id)
            except GitHubError as exc:
                logger.warning("sync failed", extra={**log_extra, "reason": exc.reason})
                await self._fail(workspace_id, source_id, exc.message)
                return
            except Exception:
                logger.exception("sync failed", extra=log_extra)
                await self._fail(workspace_id, source_id, FAILED_MESSAGE)
                return
            if summary is None:
                logger.info("sync skipped: source is gone", extra=log_extra)
                return
            logger.info(
                "source synced",
                extra={
                    **log_extra,
                    "commit": summary["commit_sha"],
                    **{k: summary["counts"][k] for k in ("added", "changed", "removed")},
                    "duration_ms": round((time.perf_counter() - started) * 1000),
                },
            )

    # ------------------------------------------------------------------------ the sync

    async def _sync(self, workspace_id: uuid.UUID, source_id: uuid.UUID) -> dict | None:
        async with self.session_factory() as db:
            source = await db.scalar(
                select(Source).where(Source.id == source_id, Source.workspace_id == workspace_id)
            )
            if source is None:
                return None
            owner, name, ref = source.repo_owner, source.repo_name, source.ref
            patterns = [glob_regex(g) for g in source.include_globs]
            existing = {
                row.source_path: row
                for row in (
                    await db.execute(
                        select(
                            Document.id,
                            Document.source_path,
                            Document.blob_sha,
                            Document.status,
                            Document.storage_key,
                            Document.chunk_count,
                        ).where(
                            Document.workspace_id == workspace_id, Document.source_id == source_id
                        )
                    )
                ).all()
            }
            # Passages this sync may add (owner's quota and the site-wide limit, Module 10).
            budget = _Budget(await limits.chunk_room(db, self.settings, workspace_id))

        snapshot = await self.github.snapshot(owner, name, ref)
        selected, skipped = self._select(snapshot.files, patterns)

        added = [f for p, f in selected.items() if p not in existing]
        changed = [
            f for p, f in selected.items() if p in existing and existing[p].blob_sha != f.blob_sha
        ]
        # Same content but never indexed successfully (failed, or interrupted): index again.
        retry = [
            existing[p].id
            for p, f in selected.items()
            if p in existing
            and existing[p].blob_sha == f.blob_sha
            and existing[p].status is not DocumentStatus.INDEXED
        ]
        removed = sorted(p for p in existing if p not in selected)

        for path in removed:
            await self._remove(workspace_id, existing[path].id, existing[path].storage_key)

        to_index: list[uuid.UUID] = []
        for file in sorted(added + changed, key=lambda f: f.path):
            data = await self.github.fetch(owner, name, snapshot.commit_sha, file.path)
            if git_blob_sha(data) != file.blob_sha:
                raise GitHubError(
                    f"Downloaded content of '{file.path}' does not match the repository.",
                    reason="corrupt",
                )
            old = existing.get(file.path)
            try:
                document_id = await self._store_file(
                    workspace_id, source_id, file, data, old, budget
                )
            except AppError as exc:  # not UTF-8 text, empty file, ...
                skipped.append({"path": file.path, "reason": exc.detail or exc.title})
                if old is not None:  # its previous version must not stay searchable
                    await self._remove(workspace_id, old.id, old.storage_key)
                    removed.append(file.path)
                continue
            to_index.append(document_id)

        for document_id in to_index + retry:
            await self.indexer.index_document(workspace_id, document_id)

        added_paths = sorted(f.path for f in added if f.path not in removed)
        changed_paths = sorted(f.path for f in changed if f.path not in removed)
        summary: dict[str, Any] = {
            "commit_sha": snapshot.commit_sha,
            "counts": {
                "added": len(added_paths),
                "changed": len(changed_paths),
                "removed": len(removed),
                "unchanged": len(selected) - len(added) - len(changed),
                "skipped": len(skipped),
            },
            "added": added_paths[:MAX_LISTED_PATHS],
            "changed": changed_paths[:MAX_LISTED_PATHS],
            "removed": sorted(removed)[:MAX_LISTED_PATHS],
            "skipped": sorted(skipped, key=lambda s: s["path"])[:MAX_LISTED_PATHS],
        }
        async with self.session_factory() as db:
            file_count = await db.scalar(
                select(func.count())
                .select_from(Document)
                .where(Document.workspace_id == workspace_id, Document.source_id == source_id)
            )
            await db.execute(
                update(Source)
                .where(Source.id == source_id, Source.workspace_id == workspace_id)
                .values(
                    status=SourceStatus.SYNCED,
                    error=None,
                    last_commit_sha=snapshot.commit_sha,
                    last_synced_at=datetime.now(UTC),
                    file_count=file_count or 0,
                    last_sync=summary,
                )
            )
            await db.commit()
        return summary

    def _select(
        self, files: list[RepoFile], patterns: list
    ) -> tuple[dict[str, RepoFile], list[dict[str, str]]]:
        """Files to keep in sync (by path), and matching files that are skipped (with why)."""
        max_bytes = self.settings.github_max_file_kb * 1024
        selected: dict[str, RepoFile] = {}
        skipped: list[dict[str, str]] = []
        for file in files:
            if not matches_any(file.path, patterns):
                continue
            if media_type_for(file.path) is None:
                skipped.append({"path": file.path, "reason": "not a supported text format"})
            elif file.size == 0:
                skipped.append({"path": file.path, "reason": "empty file"})
            elif file.size > max_bytes:
                skipped.append(
                    {
                        "path": file.path,
                        "reason": f"larger than {self.settings.github_max_file_kb} KB",
                    }
                )
            elif len(file.path) > MAX_PATH_CHARS:
                skipped.append({"path": file.path[:200] + "…", "reason": "path too long"})
            else:
                selected[file.path] = file
        if len(selected) > self.settings.github_max_files:
            raise GitHubError(
                f"{len(selected)} files match the include globs; the limit is "
                f"{self.settings.github_max_files}. Narrow the globs (e.g. 'docs/**/*.md').",
                reason="too_large",
            )
        return selected, skipped

    async def _store_file(
        self,
        workspace_id: uuid.UUID,
        source_id: uuid.UUID,
        file: RepoFile,
        data: bytes,
        old: Any | None,
        budget: _Budget,
    ) -> uuid.UUID:
        """Create the document (added) or replace its content and chunks (changed)."""
        media_type = media_type_for(file.path) or PLAIN_TEXT  # always set: filtered in _select
        extracted, drafts = await extract_chunks(media_type, data, self.settings)
        budget.take(len(drafts) - (old.chunk_count if old is not None else 0))
        document_id = old.id if old is not None else uuid.uuid4()
        key = document_key(workspace_id, document_id)
        fields = {
            "filename": display_name(file.path),
            "media_type": media_type,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "blob_sha": file.blob_sha,
            "status": DocumentStatus.READY,
            "error": None,
            "page_count": extracted.page_count,
            "chunk_count": len(drafts),
        }
        # The file itself is not stored: the chunks are in the database and the repository
        # keeps the original. storage_key is still set (unique) so every document has one.
        async with self.session_factory() as db:
            try:
                if old is None:
                    db.add(
                        Document(
                            id=document_id,
                            workspace_id=workspace_id,
                            uploaded_by=await self._creator(db, workspace_id, source_id),
                            storage_key=key,
                            source_id=source_id,
                            source_path=file.path,
                            **fields,
                        )
                    )
                    await db.flush()
                else:
                    await db.execute(
                        update(Document)
                        .where(Document.id == document_id, Document.workspace_id == workspace_id)
                        .values(**fields)
                    )
                    await db.execute(
                        delete(Chunk).where(
                            Chunk.document_id == document_id, Chunk.workspace_id == workspace_id
                        )
                    )
                db.add_all(chunk_rows(workspace_id, document_id, drafts))
                await db.commit()
            except Exception:
                await db.rollback()
                raise
        return document_id

    async def _remove(
        self, workspace_id: uuid.UUID, document_id: uuid.UUID, storage_key: str
    ) -> None:
        async with self.session_factory() as db:
            await purge_document(
                db,
                self.storage,
                self.store,
                workspace_id=workspace_id,
                document_id=document_id,
                storage_key=storage_key,
            )

    @staticmethod
    async def _creator(
        db: AsyncSession, workspace_id: uuid.UUID, source_id: uuid.UUID
    ) -> uuid.UUID | None:
        return await db.scalar(
            select(Source.created_by).where(
                Source.id == source_id, Source.workspace_id == workspace_id
            )
        )

    async def _fail(self, workspace_id: uuid.UUID, source_id: uuid.UUID, message: str) -> None:
        try:
            async with self.session_factory() as db:
                await db.execute(
                    update(Source)
                    .where(Source.id == source_id, Source.workspace_id == workspace_id)
                    .values(status=SourceStatus.FAILED, error=message[:500])
                )
                await db.commit()
        except Exception:
            logger.exception("could not record sync failure", extra={"source_id": str(source_id)})
