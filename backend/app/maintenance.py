"""Background upkeep (Module 12): finish deleting workspaces and run automatic syncs.

One pass every ``MAINTENANCE_INTERVAL_S`` (0 turns the loop off; tests call ``run_once``):

1. Workspaces marked deleted whose purge did not finish are purged again.
2. Sources with ``auto_sync`` on whose last sync started more than ``AUTO_SYNC_INTERVAL_HOURS``
   ago are synced again, one after the other (the syncer runs one sync at a time anyway).
   Each source is claimed with the same atomic update as a manual sync, so two server
   processes never sync the same source twice. A source whose workspace is deleted, or a
   site that is full, is skipped.

On a free host that sleeps when idle, the loop only runs while the server is awake: the first
pass runs shortly after start-up, so a sync that came due during the sleep runs then.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import limits
from app.connectors.sync import SourceSyncer
from app.core.config import Settings
from app.models import Source, SourceStatus, Workspace
from app.search.vector_store import VectorStore
from app.storage import Storage
from app.workspaces.lifecycle import purge_workspace

logger = logging.getLogger(__name__)

# Same rule as app/api/sources.py: a "syncing" status older than this is a dead sync.
SYNC_STALE_AFTER = timedelta(minutes=30)
FIRST_PASS_DELAY_S = 30.0


@dataclass
class PassResult:
    purged: list[uuid.UUID] = field(default_factory=list)
    synced: list[uuid.UUID] = field(default_factory=list)


class Maintenance:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: Storage,
        store: VectorStore,
        syncer: SourceSyncer,
        settings: Settings,
    ) -> None:
        self.session_factory = session_factory
        self.storage = storage
        self.store = store
        self.syncer = syncer
        self.settings = settings

    async def run_forever(self) -> None:
        interval = self.settings.maintenance_interval_s
        await asyncio.sleep(min(FIRST_PASS_DELAY_S, interval))
        while True:
            try:
                await self.run_once()
            except Exception:  # never let one bad pass stop the loop
                logger.exception("maintenance pass failed")
            await asyncio.sleep(interval)

    async def run_once(self, now: datetime | None = None) -> PassResult:
        result = PassResult()
        await self._purge_deleted(result)
        await self._auto_sync(result, now or datetime.now(UTC))
        return result

    async def _purge_deleted(self, result: PassResult) -> None:
        async with self.session_factory() as db:
            pending = list(
                await db.scalars(select(Workspace.id).where(Workspace.deleted_at.is_not(None)))
            )
        for workspace_id in pending:
            try:
                async with self.session_factory() as db:
                    await purge_workspace(db, self.storage, self.store, workspace_id)
                result.purged.append(workspace_id)
            except Exception:
                logger.exception(
                    "workspace purge failed", extra={"workspace_id": str(workspace_id)}
                )

    async def _auto_sync(self, result: PassResult, now: datetime) -> None:
        due_before = now - timedelta(hours=self.settings.auto_sync_interval_hours)
        async with self.session_factory() as db:
            if await limits.site_full(db, self.settings):
                return
            due = (
                await db.execute(
                    select(Source.id, Source.workspace_id)
                    .join(Workspace, Workspace.id == Source.workspace_id)
                    .where(
                        Source.auto_sync.is_(True),
                        Workspace.deleted_at.is_(None),
                        or_(Source.sync_started_at.is_(None), Source.sync_started_at < due_before),
                    )
                    .order_by(Source.sync_started_at.nulls_first(), Source.id)
                )
            ).all()
        for source_id, workspace_id in due:
            async with self.session_factory() as db:
                claimed = await db.execute(
                    update(Source)
                    .where(
                        Source.id == source_id,
                        Source.workspace_id == workspace_id,
                        Source.auto_sync.is_(True),
                        or_(Source.sync_started_at.is_(None), Source.sync_started_at < due_before),
                        or_(
                            Source.status != SourceStatus.SYNCING,
                            Source.sync_started_at < now - SYNC_STALE_AFTER,
                        ),
                    )
                    .values(status=SourceStatus.SYNCING, sync_started_at=now, error=None)
                )
                await db.commit()
            if claimed.rowcount == 0:
                continue  # another process took it, or it changed meanwhile
            logger.info(
                "automatic sync",
                extra={"workspace_id": str(workspace_id), "source_id": str(source_id)},
            )
            await self.syncer.sync_source(workspace_id, source_id)
            result.synced.append(source_id)
