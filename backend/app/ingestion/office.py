"""Text from Office files: Word (.docx), PowerPoint (.pptx) and Excel (.xlsx).

Office files are zip archives of XML. Before any parser sees one, ``check_office_zip`` makes
sure it is a real archive of the expected kind and that unpacking it stays small (zip bombs).
Password-protected and legacy (.doc/.ppt/.xls) files are a different container format and get a
clear error. Text only: no images, no OCR.

Sections follow the document's own structure so citations point somewhere useful:
- Word: heading styles give the heading path ("Policies > Leave"); tables become rows of cells;
- PowerPoint: one section per slide (``page`` = slide number, heading = slide title), with the
  speaker notes;
- Excel: one section per sheet (heading = sheet name); each row reads "Column: value; ...".
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, time
from typing import Any

from app.core.errors import UnprocessableError, UnsupportedMediaTypeError

logger = logging.getLogger(__name__)

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# The part every file of the kind contains (its main XML document).
_MAIN_PART = {DOCX: "word/document.xml", PPTX: "ppt/presentation.xml", XLSX: "xl/workbook.xml"}
_KIND = {DOCX: "Word document", PPTX: "PowerPoint presentation", XLSX: "Excel workbook"}

ZIP_MAGIC = b"PK\x03\x04"
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy Office files and encrypted OOXML

MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024
MAX_ZIP_MEMBERS = 10_000
MAX_SHEET_CELLS = 200_000  # per workbook: big data dumps are not documents
MAX_HEADING_CHARS = 500

LEGACY_EXTENSIONS = {".doc": ".docx", ".ppt": ".pptx", ".xls": ".xlsx"}


def legacy_format_error(extension: str) -> UnsupportedMediaTypeError:
    return UnsupportedMediaTypeError(
        f"Old Office files ({extension}) are not supported. "
        f"Open the file and save it as {LEGACY_EXTENSIONS[extension]}."
    )


def check_office_zip(media_type: str, data: bytes) -> None:
    """Refuse anything that is not a safe-to-open Office archive of ``media_type``."""
    kind = _KIND[media_type]
    if data.startswith(OLE_MAGIC):
        raise UnprocessableError(
            f"This {kind} is password-protected or saved in an old Office format. "
            "Remove the password and save it in the current format, then upload it again."
        )
    if not data.startswith(ZIP_MAGIC):
        raise UnsupportedMediaTypeError(f"The file is not a valid {kind}.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            names = {m.filename for m in members}
    except (zipfile.BadZipFile, ValueError) as exc:
        raise UnprocessableError(f"The {kind} could not be read. It may be damaged.") from exc
    if _MAIN_PART[media_type] not in names:
        raise UnsupportedMediaTypeError(f"The file is not a valid {kind}.")
    if len(members) > MAX_ZIP_MEMBERS:
        raise UnprocessableError(f"The {kind} has too many parts to process.")
    # Declared sizes; zipfile also stops reading a member that inflates past its declared size.
    if sum(m.file_size for m in members) > MAX_UNCOMPRESSED_BYTES:
        raise UnprocessableError(
            f"The {kind} unpacks to more than {MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB."
        )


def extract_office(media_type: str, data: bytes, *, max_pages: int) -> tuple[list, int | None]:
    """Sections (``app.ingestion.extract.Section``) and the page/slide count."""
    check_office_zip(media_type, data)
    kind = _KIND[media_type]
    try:
        if media_type == DOCX:
            return extract_docx(data), None
        if media_type == PPTX:
            return extract_pptx(data, max_slides=max_pages)
        return extract_xlsx(data), None
    except (UnprocessableError, UnsupportedMediaTypeError):
        raise
    except Exception as exc:  # the parsers raise many types on damaged files
        logger.info("office extraction failed", extra={"kind": kind, "error": type(exc).__name__})
        raise UnprocessableError(f"The {kind} could not be read. It may be damaged.") from exc


# ----------------------------------------------------------------------------------- Word

_HEADING_STYLE = re.compile(r"^heading\s?([1-9])$", re.IGNORECASE)


def _heading_level(paragraph: Any) -> int | None:
    style = paragraph.style
    for name in (getattr(style, "style_id", None), getattr(style, "name", None)):
        if not name:
            continue
        if name.lower() == "title":
            return 1
        match = _HEADING_STYLE.match(name.replace("Heading", "Heading "))
        if match:
            return int(match.group(1))
    return None


def _docx_blocks(document: Any) -> Iterator[Any]:
    """Paragraphs and tables of the body, in reading order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield Paragraph(child, document)
        elif tag == "tbl":
            yield Table(child, document)


def _table_rows(rows: Iterator[list[str]]) -> list[str]:
    lines = []
    for cells in rows:
        unique: list[str] = []
        for text in cells:  # merged cells repeat the same text
            text = _inline(text)
            if text and (not unique or unique[-1] != text):
                unique.append(text)
        if unique:
            lines.append(" | ".join(unique))
    return lines


def extract_docx(data: bytes) -> list:
    import docx

    from app.ingestion.extract import Section

    document = docx.Document(io.BytesIO(data))
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    lines: list[str] = []

    def flush() -> None:
        body = "\n\n".join(line for line in lines if line).strip()
        if body:
            path = " > ".join(title for _, title in stack)[:MAX_HEADING_CHARS] or None
            sections.append(Section(text=body, heading=path))
        lines.clear()

    for block in _docx_blocks(document):
        if hasattr(block, "rows"):  # a table
            rows = _table_rows([cell.text for cell in row.cells] for row in block.rows)
            lines.append("\n".join(rows))
            continue
        text = _inline(block.text)
        level = _heading_level(block)
        if level is not None and text:
            flush()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, text))
        elif text:
            lines.append(text)
    flush()
    return sections


# ----------------------------------------------------------------------------- PowerPoint


def _shape_texts(shapes: Any) -> Iterator[str]:
    for shape in shapes:
        if getattr(shape, "shape_type", None) == 6:  # MSO_SHAPE_TYPE.GROUP
            yield from _shape_texts(shape.shapes)
        elif getattr(shape, "has_table", False) and shape.has_table:
            rows = _table_rows([cell.text for cell in row.cells] for row in shape.table.rows)
            if rows:
                yield "\n".join(rows)
        elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            paragraphs = (_inline(p.text) for p in shape.text_frame.paragraphs)
            text = "\n".join(p for p in paragraphs if p)
            if text:
                yield text


def extract_pptx(data: bytes, *, max_slides: int) -> tuple[list, int]:
    from pptx import Presentation

    from app.ingestion.extract import Section

    presentation = Presentation(io.BytesIO(data))
    slides = list(presentation.slides)
    if len(slides) > max_slides:
        raise UnprocessableError(f"The presentation has more than {max_slides} slides.")
    sections: list[Section] = []
    for number, slide in enumerate(slides, start=1):
        title_shape = slide.shapes.title
        title = _inline(title_shape.text) if title_shape is not None else ""
        parts = [
            text
            for shape_text in _shape_texts(slide.shapes)
            if (text := shape_text) and _inline(text) != title
        ]
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            notes_text = _inline(notes.text) if notes is not None else ""
            if notes_text:
                parts.append(f"Notes: {notes_text}")
        body = "\n\n".join(parts) or title
        if body:
            heading = title[:MAX_HEADING_CHARS] or None
            sections.append(Section(text=body, page=number, heading=heading))
    return sections, len(slides)


# ---------------------------------------------------------------------------------- Excel


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat(" ")
    if isinstance(value, date | time):
        return value.isoformat()
    return _inline(str(value))


def extract_xlsx(data: bytes) -> list:
    import openpyxl
    from openpyxl.utils import get_column_letter

    from app.ingestion.extract import Section

    workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sections: list[Section] = []
    cells = 0
    try:
        for sheet in workbook.worksheets:
            header: list[str] | None = None
            lines: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                cells += len(row)
                if cells > MAX_SHEET_CELLS:
                    raise UnprocessableError(
                        f"The workbook has more than {MAX_SHEET_CELLS:,} cells. "
                        "Upload a smaller extract."
                    )
                values = [_cell_text(v) for v in row]
                if not any(values):
                    continue
                if header is None:  # the first non-empty row names the columns
                    header = [
                        v or f"Column {get_column_letter(i + 1)}" for i, v in enumerate(values)
                    ]
                    continue
                pairs = [
                    f"{header[i] if i < len(header) else f'Column {get_column_letter(i + 1)}'}: {v}"
                    for i, v in enumerate(values)
                    if v
                ]
                lines.append("; ".join(pairs))
            if header is not None and not lines:  # a single row: keep it as plain text
                lines.append("; ".join(h for h in header if not h.startswith("Column ")))
            body = "\n".join(line for line in lines if line)
            if body:
                sections.append(Section(text=body, heading=sheet.title[:MAX_HEADING_CHARS]))
    finally:
        workbook.close()
    return sections


def _inline(text: str) -> str:
    text = text.replace("\x00", "").replace("\x0b", " ")
    return re.sub(r"\s+", " ", text).strip()
