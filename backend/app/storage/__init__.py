"""Storage for original uploaded files.

The API depends only on the ``Storage`` protocol. Development uses ``LocalStorage`` (a folder);
production uses ``PostgresStorage`` (``app/storage/postgres.py``): a table in a separate
database, because the server's disk is wiped on every deploy.

Files from repository sources are not stored: their chunks live in the app database and the
repository itself keeps the original.
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from pathlib import Path
from typing import Annotated, Protocol

from fastapi import Depends, Request

# Keys are "<uuid>/<uuid>" style paths built by the server, never from user input.
_KEY = re.compile(r"^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$")


def document_key(workspace_id: uuid.UUID, document_id: uuid.UUID) -> str:
    return f"{workspace_id}/{document_id}"


def check_key(key: str) -> str:
    if len(key) > 512 or not _KEY.fullmatch(key):
        raise ValueError("invalid storage key")
    return key


class Storage(Protocol):
    async def put(self, key: str, data: bytes) -> None: ...

    async def get(self, key: str) -> bytes:
        """The stored bytes; ``FileNotFoundError`` if there is no such object."""
        ...

    async def exists(self, key: str) -> bool: ...

    async def delete(self, key: str) -> None:
        """Remove the object. Deleting a missing object is not an error."""
        ...

    async def ping(self) -> None:
        """Raise if the storage cannot be reached (readiness check)."""
        ...

    async def close(self) -> None: ...


class LocalStorage:
    """Files under a root folder. Writes are atomic (temporary file, then rename)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        return self.root / check_key(key)

    async def put(self, key: str, data: bytes) -> None:
        await asyncio.to_thread(self._put_sync, self._path(key), data)

    async def get(self, key: str) -> bytes:
        return await asyncio.to_thread(self._path(key).read_bytes)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._path(key).is_file)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    async def ping(self) -> None:
        return None

    async def close(self) -> None:
        return None

    @staticmethod
    def _put_sync(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


StorageDep = Annotated[Storage, Depends(get_storage)]
