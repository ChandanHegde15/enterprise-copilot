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
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.auth.deps import AppSettings, DbSession
from app.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
    ServiceUnavailableError,
    UnprocessableError,
    UnsupportedMediaTypeError,
)
from app.ingestion.chunking import chunk_sections
from app.ingestion.extract import clean_filename, detect_media_type, extract
from app.models import Chunk, Document, DocumentStatus
from app.search import IndexerDep, VectorStoreDep
from app.search.vector_store import VectorStore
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
    responses={409: {"description": "The same file is already in this workspace"}},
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
    """Upload a PDF, Markdown or text file (multipart field ``file``).

    The response says ``ready``; indexing then runs in the background (poll the document until
    ``indexed`` or ``failed``).
    """
    data, raw_filename = await _read_upload(request, settings.max_upload_bytes)
    filename = clean_filename(raw_filename)
    media_type = detect_media_type(filename, data)
    sha256 = hashlib.sha256(data).hexdigest()
    workspace_id = access.workspace.id

    existing = await _find_by_hash(db, workspace_id, sha256)
    if existing is not None:
        raise _duplicate(existing)

    # pypdf is CPU-bound: keep it off the event loop.
    extracted = await run_in_threadpool(
        extract, media_type, data, max_pdf_pages=settings.max_pdf_pages
    )
    drafts = chunk_sections(
        extracted.sections, size=settings.chunk_size_chars, overlap=settings.chunk_overlap_chars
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
        db.add_all(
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
        )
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
) -> list[Document]:
    rows = await db.scalars(
        select(Document)
        .where(Document.workspace_id == access.workspace.id)
        .order_by(Document.created_at.desc(), Document.id)
        .limit(limit)
        .offset(offset)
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
    """Delete the stored file, the vectors, the chunks and the document (uploader or owner)."""
    document = await _get_document(db, access, document_id)
    if document.uploaded_by != access.user.id and not access.is_owner:
        raise ForbiddenError("Only the uploader or the workspace owner can delete this document.")
    workspace_id = access.workspace.id
    # Order: file, vectors, rows. If a step fails the row is still there, so retrying the
    # delete finishes the job; nothing is ever orphaned (requirement R11).
    await storage.delete(document.storage_key)
    await _delete_vectors(store, workspace_id, document.id)
    await db.execute(
        delete(Document).where(
            Document.id == document.id, Document.workspace_id == access.workspace.id
        )
    )  # chunks follow through ON DELETE CASCADE
    await db.commit()
    # Again after the rows are gone: an indexing run that was still writing when the first
    # delete ran has now either finished (removed here) or will see the row missing and clean
    # up itself. Best effort; search ignores vectors without a chunk row anyway.
    try:
        await store.delete_document(workspace_id, document.id)
    except Exception:
        logger.warning("second vector delete failed", extra={"document_id": str(document.id)})
    logger.info(
        "document deleted",
        extra={"workspace_id": str(access.workspace.id), "document_id": str(document.id)},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------------- helpers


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


async def _find_by_hash(db: AsyncSession, workspace_id: uuid.UUID, sha256: str) -> uuid.UUID | None:
    return await db.scalar(
        select(Document.id).where(Document.workspace_id == workspace_id, Document.sha256 == sha256)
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
