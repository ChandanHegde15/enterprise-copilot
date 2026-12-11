"""Word, PowerPoint and Excel extraction, and the checks before any parser runs."""

from __future__ import annotations

import io
import zipfile

import pytest

from app.core.errors import UnprocessableError, UnsupportedMediaTypeError
from app.ingestion import office
from app.ingestion.extract import detect_media_type, extract
from app.ingestion.office import DOCX, OLE_MAGIC, PPTX, XLSX
from tests.office_factory import SAMPLE_XLSX_ROWS, make_docx, make_pptx, make_xlsx


def run(filename: str, data: bytes):
    media_type = detect_media_type(filename, data)
    return media_type, extract(media_type, data, max_pdf_pages=50)


# ----------------------------------------------------------------------------------- Word


def test_docx_heading_paths_paragraphs_and_tables() -> None:
    data = make_docx(
        [
            ("title", "Employee handbook"),
            ("p", "Welcome to the company."),
            ("h1", "Policies"),
            ("h2", "Leave"),
            ("p", "Everyone gets   25 days of paid leave."),
            ("table", [["Type", "Days"], ["Sick", "10"], ["Parental", "90"]]),
            ("h2", "Travel"),
            ("p", "Book trains for trips under four hours."),
            ("h1", "Security"),
            ("p", "Lock your screen."),
        ]
    )
    media_type, extracted = run("handbook.docx", data)
    assert media_type == DOCX
    assert extracted.page_count is None
    assert [(s.heading, s.text) for s in extracted.sections] == [
        ("Employee handbook", "Welcome to the company."),
        (
            "Policies > Leave",
            "Everyone gets 25 days of paid leave.\n\nType | Days\nSick | 10\nParental | 90",
        ),
        ("Policies > Travel", "Book trains for trips under four hours."),
        ("Security", "Lock your screen."),
    ]


def test_docx_without_text_is_refused() -> None:
    with pytest.raises(UnprocessableError, match="No text found"):
        run("empty.docx", make_docx([]))


# ----------------------------------------------------------------------------- PowerPoint


def test_pptx_one_section_per_slide_with_title_notes_and_tables() -> None:
    data = make_pptx(
        [
            {"title": "Q3 plan", "bullets": ["Hire two engineers", "Ship search"]},
            {"title": "Budget", "table": [["Item", "Cost"], ["GPUs", "0"]], "notes": "Free tier"},
            {"title": None},  # empty slide: skipped
            {"title": "Thanks"},
        ]
    )
    media_type, extracted = run("deck.pptx", data)
    assert media_type == PPTX
    assert extracted.page_count == 4
    assert [(s.page, s.heading, s.text) for s in extracted.sections] == [
        (1, "Q3 plan", "Hire two engineers\nShip search"),
        (2, "Budget", "Item | Cost\nGPUs | 0\n\nNotes: Free tier"),
        (4, "Thanks", "Thanks"),
    ]


def test_pptx_over_the_page_limit_is_refused() -> None:
    data = make_pptx([{"title": f"Slide {i}"} for i in range(3)])
    with pytest.raises(UnprocessableError, match="more than 2 slides"):
        extract(PPTX, data, max_pdf_pages=2)


# ---------------------------------------------------------------------------------- Excel


def test_xlsx_rows_read_as_column_value_pairs_per_sheet() -> None:
    data = make_xlsx({"People": SAMPLE_XLSX_ROWS, "Empty": [], "Note": [["Only a title"]]})
    media_type, extracted = run("people.xlsx", data)
    assert media_type == XLSX
    assert [(s.heading, s.text) for s in extracted.sections] == [
        (
            "People",
            "Name: Asha; Team: Platform; Start date: 2026-01-05; Laptops: 2\n"
            "Name: Ravi; Team: Security; Start date: 2026-03-01; Laptops: 1",
        ),
        ("Note", "Only a title"),
    ]


def test_xlsx_cell_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(office, "MAX_SHEET_CELLS", 10)
    data = make_xlsx({"Big": [[1, 2, 3, 4]] * 5})
    with pytest.raises(UnprocessableError, match="more than 10 cells"):
        run("big.xlsx", data)


# ------------------------------------------------------------------- checks before parsing


@pytest.mark.parametrize(
    ("extension", "modern"), [(".doc", ".docx"), (".ppt", ".pptx"), (".xls", ".xlsx")]
)
def test_legacy_office_files_get_a_clear_message(extension: str, modern: str) -> None:
    with pytest.raises(UnsupportedMediaTypeError, match=f"save it as \\{modern}"):
        detect_media_type(f"old{extension}", OLE_MAGIC + b"\x00" * 100)


def test_password_protected_office_file_is_explained() -> None:
    # Encrypted .docx/.xlsx/.pptx files are OLE containers, not zip archives.
    with pytest.raises(UnprocessableError, match="password-protected"):
        detect_media_type("secret.docx", OLE_MAGIC + b"\x00" * 100)


def test_file_that_is_not_a_zip_is_refused() -> None:
    with pytest.raises(UnsupportedMediaTypeError, match="not a valid Word document"):
        detect_media_type("fake.docx", b"just some text")


def test_wrong_kind_of_office_file_is_refused() -> None:
    workbook = make_xlsx({"Sheet": [["a"]]})
    with pytest.raises(UnsupportedMediaTypeError, match="not a valid PowerPoint presentation"):
        detect_media_type("renamed.pptx", workbook)


def test_damaged_archive_is_refused() -> None:
    data = make_docx([("p", "hello")])
    with pytest.raises(UnprocessableError, match="could not be read"):
        detect_media_type("broken.docx", data[: len(data) // 2])


def test_zip_bomb_is_refused_before_unpacking(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"<w/>")
        archive.writestr("word/padding.bin", b"\x00" * (2 * 1024 * 1024))  # compresses to ~2 KB
    data = out.getvalue()
    assert len(data) < 20_000
    monkeypatch.setattr(office, "MAX_UNCOMPRESSED_BYTES", 1024 * 1024)
    with pytest.raises(UnprocessableError, match="unpacks to more than 1 MB"):
        detect_media_type("bomb.docx", data)


def test_parser_failure_becomes_a_clear_422() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", b"<not really word xml")
    with pytest.raises(UnprocessableError, match="Word document could not be read"):
        run("odd.docx", out.getvalue())
