"""Original files in a separate PostgreSQL database (production; FINAL_PLAN.md §5b step 1).

Render's disk is wiped on every deploy, and object storage on a free plan needs a card or
pauses when idle. So uploads live in a table ``stored_files`` in a **second** database
(``FILES_DATABASE_URL``, its own free Neon project): files can never fill the app database.

The table is not part of the app's Alembic chain (it lives in another database). It is
created with ``CREATE TABLE IF NOT EXISTS`` the first time the storage is used.
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    LargeBinary,
    MetaData,
    String,
    Table,
    Uuid,
    delete,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.storage import check_key

files_metadata = MetaData()  # deliberately not app.db.base's metadata (another database)

stored_files = Table(
    "stored_files",
    files_metadata,
    Column("key", String(512), primary_key=True),
    Column("workspace_id", Uuid, nullable=False, index=True),
    Column("size", BigInteger, nullable=False),
    Column("content", LargeBinary, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


def workspace_of(key: str) -> uuid.UUID:
    """Keys are ``<workspace_id>/<document_id>`` (``document_key``)."""
    first = check_key(key).split("/", 1)[0]
    try:
        return uuid.UUID(first)
    except ValueError:
        raise ValueError("storage key must start with a workspace ID") from None


class PostgresStorage:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self._schema_ready = False
        self._schema_lock = asyncio.Lock()

    @classmethod
    def from_url(cls, url: str, *, connect_timeout_s: float) -> PostgresStorage:
        engine = create_async_engine(
            url,
            pool_size=2,
            max_overflow=2,
            pool_pre_ping=True,  # Neon drops idle connections
            pool_recycle=300,
            connect_args={"timeout": connect_timeout_s},
        )
        return cls(engine)

    async def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        async with self._schema_lock:
            if not self._schema_ready:
                async with self.engine.begin() as conn:
                    await conn.run_sync(files_metadata.create_all, checkfirst=True)
                self._schema_ready = True

    async def put(self, key: str, data: bytes) -> None:
        workspace_id = workspace_of(key)
        await self.ensure_schema()
        values = {"key": key, "workspace_id": workspace_id, "size": len(data), "content": data}
        statement = pg_insert(stored_files).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[stored_files.c.key],
            set_={"size": statement.excluded.size, "content": statement.excluded.content},
        )
        async with self.engine.begin() as conn:
            await conn.execute(statement)

    async def get(self, key: str) -> bytes:
        check_key(key)
        await self.ensure_schema()
        async with self.engine.connect() as conn:
            content = await conn.scalar(
                select(stored_files.c.content).where(stored_files.c.key == key)
            )
        if content is None:
            raise FileNotFoundError(key)
        return bytes(content)

    async def exists(self, key: str) -> bool:
        check_key(key)
        await self.ensure_schema()
        async with self.engine.connect() as conn:
            found = await conn.scalar(select(stored_files.c.key).where(stored_files.c.key == key))
        return found is not None

    async def delete(self, key: str) -> None:
        check_key(key)
        await self.ensure_schema()
        async with self.engine.begin() as conn:
            await conn.execute(delete(stored_files).where(stored_files.c.key == key))

    async def ping(self) -> None:
        async with self.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def close(self) -> None:
        await self.engine.dispose()
