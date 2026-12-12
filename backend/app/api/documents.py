"""Documents: upload, list, inspect chunks, reindex, delete (requirements R5, R6, R11).

After upload the document is ``ready`` (chunked) and indexing runs in the background until it
is ``indexed`` (searchable) or ``failed``.

Every route resolves the workspace through ``MemberAccess`` and every query filters by
``workspace_id``, so a document in another workspace behaves exactly like a missing one (404).
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile

from app import limits
from app.auth.deps import AppSettings, DbSession
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
    UnprocessableError,
    UnsupportedMediaTypeError,
)
from app.ingestion.extract import clean_filename, detect_media_type
from app.ingestion.lifecycle import chunk_rows, extract_chunks, purge_document
from app.models import Chunk, Document, DocumentStatus, UsageKind
from app.search import IndexerDep, VectorStoreDep
from app.storage import StorageDep, document_key
from app.workspaces.access import MemberAccess, WorkspaceAccess

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/workspaces/{workspace_id}/documents", tags=["documents"])

# Room for the multipart boundaries and part headers around the file itself.
MULTIPART_OVERHEAD_BYTES = 64 * 1024

_UPLOAD_BODY = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    status: DocumentStatus
    error: str | None
    page_count: int | None
    chunk_count: int
    uploaded_by: uuid.UUID | None
    source_id: uuid.UUID | None  # set for files from a repository source
    source_path: str | None
    created_at: datetime


class ChunkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ordinal: int
    text: str
    page: int | None
    heading: str | None
    char_count: int


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=DocumentOut,
    openapi_extra=_UPLOAD_BODY,
    responses={
        409: {"description": "The same file is already in this workspace"},
        413: {"description": "Too large, or the owner's storage or passage quota is used"},
        429: {"description": "Upload rate limit reached (see Retry-After)"},
        503: {"description": "The demo is full: new uploads are paused"},
    },
)
async def upload_document(
    request: Request,
    access: MemberAccess,
    db: DbSession,
    storage: StorageDep,
    settings: AppSettings,
    indexer: IndexerDep,
    background: BackgroundTasks,
) -> Document:
    """Upload a PDF, Word, PowerPoint, Excel, Markdown or text file (multipart field ``file``).

    The response says ``ready``; indexing then runs in the background (poll the document until
    ``indexed`` or ``failed``).
    """
    access.require_contributor()
    workspace_id = access.workspace.id
    await limits.check_site_room(db, settings)
    await limits.consume(db, settings, access.user.id, UsageKind.UPLOAD)
    data, raw_filename = await _read_upload(request, settings.max_upload_bytes)
    filename = clean_filename(raw_filename)
    media_type = detect_media_type(filename, data)
    sha256 = hashlib.sha256(data).hexdigest()

    existing = await _find_by_hash(db, workspace_id, sha256)
    if existing is not None:
        raise _duplicate(existing)
    await _check_workspace_storage(db, workspace_id, len(data), settings.workspace_storage_bytes)
    owner_id = await limits.workspace_owner(db, workspace_id)
    await limits.check_storage_quota(
        db, settings, owner_id=owner_id, is_owner=access.is_owner, new_bytes=len(data)
    )

    extracted, drafts = await extract_chunks(media_type, data, settings)
    # Two uploads at the same moment can both pass; the overshoot is at most one file each.
    await limits.check_chunk_quota(
        db, settings, owner_id=owner_id, is_owner=access.is_owner, new_chunks=len(drafts)
    )

    document_id = uuid.uuid4()
    key = document_key(workspace_id, document_id)
    document = Document(
        id=document_id,
        workspace_id=workspace_id,
        uploaded_by=access.user.id,
        filename=filename,
        media_type=media_type,
        size_bytes=len(data),
        sha256=sha256,
        storage_key=key,
        status=DocumentStatus.READY,
        page_count=extracted.page_count,
        chunk_count=len(drafts),
    )
    await storage.put(key, data)
    try:
        db.add(document)
        await db.flush()
        db.add_all(chunk_rows(workspace_id, document_id, drafts))
        await db.commit()
    except IntegrityError as exc:
        # Lost a race with an identical upload: report it like any other duplicate.
        await db.rollback()
        await storage.delete(key)
        existing = await _find_by_hash(db, workspace_id, sha256)
        if existing is None:
            raise
        raise _duplicate(existing) from exc
    except Exception:
        await db.rollback()
        await storage.delete(key)  # never leave a stored file without its row
        raise

    logger.info(
        "document uploaded",
        extra={
            "workspace_id": str(workspace_id),
            "document_id": str(document_id),
            "media_type": media_type,
            "size_bytes": len(data),
            "chunks": len(drafts),
        },
    )
    await db.refresh(document)
    background.add_task(indexer.index_document, workspace_id, document_id)
    return document


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    access: MemberAccess,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    source_id: uuid.UUID | None = Query(default=None, description="Only files from this source"),
) -> list[Document]:
    query = select(Document).where(Document.workspace_id == access.workspace.id)
    if source_id is not None:
        query = query.where(Document.source_id == source_id)
    rows = await db.scalars(
        query.order_by(Document.created_at.desc(), Document.id).limit(limit).offset(offset)
    )
    return list(rows)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(document_id: uuid.UUID, access: MemberAccess, db: DbSession) -> Document:
    return await _get_document(db, access, document_id)


@router.get("/{document_id}/chunks", response_model=list[ChunkOut])
async def list_chunks(
    document_id: uuid.UUID,
    access: MemberAccess,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> list[Chunk]:
    document = await _get_document(db, access, document_id)
    rows = await db.scalars(
        select(Chunk)
        .where(Chunk.workspace_id == access.workspace.id, Chunk.document_id == document.id)
        .order_by(Chunk.ordinal)
        .limit(limit)
        .offset(offset)
    )
    return list(rows)


class PassageOut(BaseModel):
    """One chunk with the chunks around it, for showing a citation in context."""

    document: DocumentOut
    chunk: ChunkOut
    before: list[ChunkOut]  # in reading order, nearest last
    after: list[ChunkOut]  # in reading order, nearest first


@router.get("/{document_id}/chunks/{chunk_id}", response_model=PassageOut)
async def get_passage(
    document_id: uuid.UUID,
    chunk_id: uuid.UUID,
    access: MemberAccess,
    db: DbSession,
    context: int = Query(default=1, ge=0, le=3, description="Neighbouring chunks on each side"),
) -> PassageOut:
    """A chunk plus up to ``context`` neighbours on each side (the evidence panel)."""
    document = await _get_document(db, access, document_id)
    chunk = await db.scalar(
        select(Chunk).where(
            Chunk.id == chunk_id,
            Chunk.document_id == document.id,
            Chunk.workspace_id == access.workspace.id,
        )
    )
    if chunk is None:
        raise NotFoundError("Passage not found.")
    neighbours = list(
        await db.scalars(
            select(Chunk)
            .where(
                Chunk.workspace_id == access.workspace.id,
                Chunk.document_id == document.id,
                Chunk.ordinal >= chunk.ordinal - context,
                Chunk.ordinal <= chunk.ordinal + context,
                Chunk.id != chunk.id,
            )
            .order_by(Chunk.ordinal)
        )
    )
    return PassageOut(
        document=DocumentOut.model_validate(document),
        chunk=ChunkOut.model_validate(chunk),
        before=[ChunkOut.model_validate(c) for c in neighbours if c.ordinal < chunk.ordinal],
        after=[ChunkOut.model_validate(c) for c in neighbours if c.ordinal > chunk.ordinal],
    )


@router.post(
    "/{document_id}/reindex", status_code=status.HTTP_202_ACCEPTED, response_model=DocumentOut
)
async def reindex_document(
    document_id: uuid.UUID,
    access: MemberAccess,
    db: DbSession,
    indexer: IndexerDep,
    background: BackgroundTasks,
) -> Document:
    """Index the document again (for example after ``failed``). Safe to repeat."""
    access.require_contributor()
    document = await _get_document(db, access, document_id)
    document.status = DocumentStatus.READY
    document.error = None
    await db.commit()
    background.add_task(indexer.index_document, access.workspace.id, document.id)
    return document


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    access: MemberAccess,
    db: DbSession,
    storage: StorageDep,
    store: VectorStoreDep,
) -> Response:
    """Delete the stored file, the vectors, the chunks and the document (uploader or owner).

    Files from a repository are managed by their source: remove them from the repository (or
    delete the source) instead.
    """
    document = await _get_document(db, access, document_id)
    if document.source_id is not None:
        raise ConflictError(
            "This file comes from a repository source. Remove it there and sync, "
            "or delete the source.",
            extra={"source_id": str(document.source_id)},
        )
    if not access.can_contribute or (
        document.uploaded_by != access.user.id and not access.is_admin
    ):
        raise ForbiddenError("Only the uploader, an admin or the owner can delete this document.")
    await purge_document(
        db,
        storage,
        store,
        workspace_id=access.workspace.id,
        document_id=document.id,
        storage_key=document.storage_key,
    )
    logger.info(
        "document deleted",
        extra={"workspace_id": str(access.workspace.id), "document_id": str(document.id)},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------- helpers


async def _check_workspace_storage(
    db: AsyncSession, workspace_id: uuid.UUID, size: int, limit: int
) -> None:
    """Uploaded files of a workspace share one quota (repository files are not stored).

    Two uploads at the same moment can both pass; the overshoot is at most one file.
    """
    used = await db.scalar(
        select(func.coalesce(func.sum(Document.size_bytes), 0)).where(
            Document.workspace_id == workspace_id, Document.source_id.is_(None)
        )
    )
    if used + size > limit:
        mb = 1024 * 1024
        raise PayloadTooLargeError(
            f"This workspace's uploaded files are limited to {limit // mb} MB in total "
            f"({used / mb:.1f} MB used). Delete documents you no longer need to make room.",
            extra={"used_bytes": int(used), "limit_bytes": limit},
        )


async def _read_upload(request: Request, limit: int) -> tuple[bytes, str | None]:
    """Read the multipart field ``file``, refusing bodies over the limit before parsing."""
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        raise UnsupportedMediaTypeError("Send the file as multipart/form-data in a field 'file'.")
    too_large = PayloadTooLargeError(f"The file is larger than {limit // (1024 * 1024)} MB.")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + MULTIPART_OVERHEAD_BYTES:
        raise too_large

    form = await request.form(max_files=1, max_fields=5)
    try:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise UnprocessableError("Send the file in a multipart field named 'file'.")
        data = await upload.read(limit + 1)
        if len(data) > limit:
            raise too_large
        if not data:
            raise UnprocessableError("The file is empty.")
        return data, upload.filename
    finally:
        await form.close()


async def _find_by_hash(db: AsyncSession, workspace_id: uuid.UUID, sha256: str) -> uuid.UUID | None:
    return await db.scalar(
        select(Document.id).where(
            Document.workspace_id == workspace_id,
            Document.sha256 == sha256,
            Document.source_id.is_(None),  # files from a repository are not duplicates
        )
    )


def _duplicate(existing_id: uuid.UUID) -> ConflictError:
    return ConflictError(
        "This file is already in the workspace.", extra={"document_id": str(existing_id)}
    )


async def _get_document(
    db: AsyncSession, access: WorkspaceAccess, document_id: uuid.UUID
) -> Document:
    document = await db.scalar(
        select(Document).where(
            Document.id == document_id, Document.workspace_id == access.workspace.id
        )
    )
    if document is None:
        raise NotFoundError("Document not found.")
    return document
