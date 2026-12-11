"""File checks and text extraction for uploaded documents.

Supported: PDF (text layer; scanned PDFs without text are rejected, no OCR), Markdown, plain
text, and Word, PowerPoint and Excel files (``app/ingestion/office.py``). Extraction returns
*sections*: runs of text that share a page number and a heading, so every chunk cut from a
section can be cited precisely.
"""

from __future__ import annotations

import io
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath

from pypdf import PasswordType, PdfReader

from app.core.errors import AppError, UnprocessableError, UnsupportedMediaTypeError
from app.ingestion.office import (
    DOCX,
    LEGACY_EXTENSIONS,
    PPTX,
    XLSX,
    check_office_zip,
    extract_office,
    legacy_format_error,
)

logger = logging.getLogger(__name__)

PDF = "application/pdf"
MARKDOWN = "text/markdown"
PLAIN_TEXT = "text/plain"

MEDIA_TYPES = {
    ".pdf": PDF,
    ".md": MARKDOWN,
    ".markdown": MARKDOWN,
    ".txt": PLAIN_TEXT,
    ".docx": DOCX,
    ".pptx": PPTX,
    ".xlsx": XLSX,
}
OFFICE = {DOCX, PPTX, XLSX}
SUPPORTED_EXTENSIONS = ", ".join(sorted(MEDIA_TYPES))
MAX_HEADING_CHARS = 500


@dataclass(frozen=True)
class Section:
    text: str
    page: int | None = None  # 1-based page number (PDF only)
    heading: str | None = None


@dataclass(frozen=True)
class Extracted:
    sections: list[Section]
    page_count: int | None = None


# ------------------------------------------------------------------------------- checks


def clean_filename(raw: str | None) -> str:
    """The file's base name without any client-supplied path or control characters."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip()
    if not name or name in (".", ".."):
        raise UnprocessableError("The file needs a name.")
    if len(name) > 255:
        suffix = PurePosixPath(name).suffix[:20]  # keep the extension when shortening
        name = name[: 255 - len(suffix)] + suffix
    return name


def detect_media_type(filename: str, data: bytes) -> str:
    """Accept a file only if its extension is supported and its content matches it."""
    suffix = PurePosixPath(filename.lower()).suffix
    media_type = MEDIA_TYPES.get(suffix)
    if media_type is None and suffix in LEGACY_EXTENSIONS:
        raise legacy_format_error(suffix)
    if media_type is None:
        raise UnsupportedMediaTypeError(
            f"Only these file types are supported: {SUPPORTED_EXTENSIONS}."
        )
    if media_type == PDF:
        if not data.startswith(b"%PDF-"):
            raise UnsupportedMediaTypeError("The file is not a valid PDF.")
    elif media_type in OFFICE:
        check_office_zip(media_type, data)
    else:
        decode_text(data)  # raises if it is not text
    return media_type


def decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise UnsupportedMediaTypeError("The file is not a text file.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise UnsupportedMediaTypeError("Text files must be UTF-8 encoded.") from exc


# ----------------------------------------------------------------------------- extraction


def extract(media_type: str, data: bytes, *, max_pdf_pages: int) -> Extracted:
    if media_type == PDF:
        extracted = extract_pdf(data, max_pages=max_pdf_pages)
    elif media_type in OFFICE:
        sections, page_count = extract_office(media_type, data, max_pages=max_pdf_pages)
        extracted = Extracted(sections=sections, page_count=page_count)
    elif media_type == MARKDOWN:
        extracted = Extracted(extract_markdown(decode_text(data)))
    else:
        extracted = Extracted(extract_plain_text(decode_text(data)))
    if not extracted.sections:
        if media_type == PDF:
            raise UnprocessableError(
                "No text could be extracted. Scanned PDFs (images only) are not supported."
            )
        if media_type in OFFICE:
            raise UnprocessableError("No text found. Images and scanned pages are not read.")
        raise UnprocessableError("The file contains no text.")
    return extracted


def extract_pdf(data: bytes, *, max_pages: int) -> Extracted:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and reader.decrypt("") == PasswordType.NOT_DECRYPTED:
            raise UnprocessableError("Password-protected PDFs are not supported.")
        page_count = len(reader.pages)
        if page_count > max_pages:
            raise UnprocessableError(f"The PDF has more than {max_pages} pages.")
        headings = _outline_headings(reader, page_count)
        sections = []
        for index, page in enumerate(reader.pages):
            text = _clean_pdf_text(page.extract_text() or "")
            if text:
                sections.append(Section(text=text, page=index + 1, heading=headings.get(index)))
    except AppError:
        raise
    except Exception as exc:  # pypdf raises many types on damaged files
        logger.info("pdf extraction failed", extra={"error": type(exc).__name__})
        raise UnprocessableError("The PDF could not be read. It may be damaged.") from exc
    return Extracted(sections=sections, page_count=page_count)


def _outline_headings(reader: PdfReader, page_count: int) -> dict[int, str]:
    """Map each page index to the PDF bookmark (outline) title in effect on that page.

    A bookmark applies from its page until the next bookmark. This is approximate when a
    bookmark points to the middle of a page, but gives citations useful section names.
    """
    entries: list[tuple[int, str]] = []

    def walk(items: list[object]) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item)
                continue
            try:
                page_index = reader.get_destination_page_number(item)  # type: ignore[arg-type]
                title = _normalize_inline(str(getattr(item, "title", "") or ""))
            except Exception:  # noqa: S112 - a broken bookmark must not fail the upload
                continue
            if title and page_index is not None and 0 <= page_index < page_count:
                entries.append((page_index, title[:MAX_HEADING_CHARS]))

    try:
        walk(reader.outline)
    except Exception:  # a damaged outline is not worth rejecting the document
        return {}

    entries.sort(key=lambda entry: entry[0])  # stable: keeps document order within a page
    headings: dict[int, str] = {}
    current: str | None = None
    position = 0
    for page_index in range(page_count):
        while position < len(entries) and entries[position][0] <= page_index:
            current = entries[position][1]
            position += 1
        if current is not None:
            headings[page_index] = current
    return headings


_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def extract_markdown(text: str) -> list[Section]:
    """Split at ATX headings (``#`` to ``######``), ignoring ``#`` lines inside code fences.

    Each section's heading is the path of enclosing headings, e.g. ``Setup > Install``.
    """
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []
    fence: str | None = None

    def flush() -> None:
        body = _clean_text("\n".join(lines))
        if body:
            path = " > ".join(title for _, title in stack) or None
            sections.append(Section(text=body, heading=path[:MAX_HEADING_CHARS] if path else None))
        lines.clear()

    for line in _normalize_newlines(text).split("\n"):
        fence_match = _FENCE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if fence is None:
                fence = marker[0]
            elif marker[0] == fence:
                fence = None
        heading = None if fence is not None or fence_match else _HEADING.match(line)
        if heading:
            flush()
            level, title = len(heading.group(1)), _normalize_inline(heading.group(2))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
        else:
            lines.append(line)
    flush()
    return sections


def extract_plain_text(text: str) -> list[Section]:
    body = _clean_text(text)
    return [Section(text=body)] if body else []


# -------------------------------------------------------------------------------- cleanup


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _normalize_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clean_text(text: str) -> str:
    """Make text safe to store (PostgreSQL rejects NUL; lone surrogates cannot be encoded),
    trim trailing spaces and collapse runs of blank lines. Line structure is kept."""
    text = _normalize_newlines(text).replace("\x00", "")
    text = text.encode("utf-8", "replace").decode("utf-8")
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _clean_pdf_text(text: str) -> str:
    """PDF text arrives as visual lines. Join lines into paragraphs (blank lines separate
    paragraphs) so chunking can split at sentence boundaries."""
    text = _clean_text(text)
    paragraphs = (_normalize_inline(p) for p in re.split(r"\n\s*\n", text))
    return "\n\n".join(p for p in paragraphs if p)
