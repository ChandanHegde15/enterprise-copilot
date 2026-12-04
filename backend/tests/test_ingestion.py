"""Unit tests: file checks, text extraction, chunking and local storage."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.errors import UnprocessableError, UnsupportedMediaTypeError
from app.ingestion.chunking import chunk_sections, split_text
from app.ingestion.extract import (
    MARKDOWN,
    PDF,
    PLAIN_TEXT,
    Section,
    clean_filename,
    detect_media_type,
    extract,
    extract_markdown,
    extract_pdf,
)
from app.storage import LocalStorage, document_key
from tests.conftest import make_settings
from tests.pdf_factory import make_pdf

# ---------------------------------------------------------------------------- file checks


@pytest.mark.parametrize(
    ("filename", "data", "expected"),
    [
        ("report.pdf", b"%PDF-1.7 rest", PDF),
        ("REPORT.PDF", b"%PDF-1.4", PDF),
        ("notes.md", b"# Title\nbody", MARKDOWN),
        ("notes.markdown", b"text", MARKDOWN),
        ("readme.txt", "caf\u00e9".encode(), PLAIN_TEXT),
        ("bom.txt", b"\xef\xbb\xbfhello", PLAIN_TEXT),
    ],
)
def test_supported_files_are_accepted(filename: str, data: bytes, expected: str) -> None:
    assert detect_media_type(filename, data) == expected


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("virus.exe", b"MZ\x90\x00"),
        ("archive.zip", b"PK\x03\x04"),
        ("photo.png", b"\x89PNG\r\n"),
        ("noextension", b"hello"),
        ("fake.pdf", b"MZ\x90\x00 an executable renamed to .pdf"),
        ("fake.pdf", b"just text"),
        ("binary.txt", b"abc\x00def"),
        ("latin1.md", "caf\u00e9".encode("latin-1")),
    ],
)
def test_bad_file_types_are_rejected(filename: str, data: bytes) -> None:
    with pytest.raises(UnsupportedMediaTypeError):
        detect_media_type(filename, data)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("C:\\Users\\me\\secret\\report.pdf", "report.pdf"),
        ("../../etc/passwd.txt", "passwd.txt"),
        ("evil\x00name\n.txt", "evilname.txt"),
        ("  spaced.md  ", "spaced.md"),
    ],
)
def test_filenames_are_cleaned(raw: str, expected: str) -> None:
    assert clean_filename(raw) == expected


def test_long_filenames_keep_their_extension() -> None:
    name = clean_filename("a" * 400 + ".pdf")
    assert len(name) == 255
    assert name.endswith(".pdf")


@pytest.mark.parametrize("raw", [None, "", "   ", "..", "dir/"])
def test_missing_filename_is_rejected(raw: str | None) -> None:
    with pytest.raises(UnprocessableError):
        clean_filename(raw)


# ---------------------------------------------------------------------------- extraction


def test_pdf_text_keeps_page_numbers() -> None:
    data = make_pdf([["Alpha page one."], ["Beta page two."], ["Gamma page three."]])
    extracted = extract_pdf(data, max_pages=10)
    assert extracted.page_count == 3
    assert [(s.page, s.text) for s in extracted.sections] == [
        (1, "Alpha page one."),
        (2, "Beta page two."),
        (3, "Gamma page three."),
    ]


def test_pdf_lines_are_joined_and_blank_pages_skipped() -> None:
    data = make_pdf([["First line of a", "sentence (here)."], [], ["Last page."]])
    extracted = extract_pdf(data, max_pages=10)
    assert extracted.page_count == 3
    assert [(s.page, s.text) for s in extracted.sections] == [
        (1, "First line of a sentence (here)."),
        (3, "Last page."),
    ]


def test_pdf_bookmarks_become_headings() -> None:
    data = make_pdf(
        [["Cover."], ["Intro text."], ["More intro."], ["Setup text."]],
        outline=[("Introduction", 1), ("Setup", 3)],
    )
    sections = extract_pdf(data, max_pages=10).sections
    assert [(s.page, s.heading) for s in sections] == [
        (1, None),
        (2, "Introduction"),
        (3, "Introduction"),
        (4, "Setup"),
    ]


def test_pdf_with_too_many_pages_is_rejected() -> None:
    with pytest.raises(UnprocessableError, match="more than 2 pages"):
        extract_pdf(make_pdf([["a"], ["b"], ["c"]]), max_pages=2)


def test_damaged_pdf_is_rejected() -> None:
    with pytest.raises(UnprocessableError, match="could not be read"):
        extract_pdf(b"%PDF-1.4\n garbage without objects", max_pages=10)


def test_pdf_without_text_is_rejected() -> None:
    with pytest.raises(UnprocessableError, match="Scanned PDFs"):
        extract(PDF, make_pdf([[], []]), max_pdf_pages=10)


def test_empty_text_file_is_rejected() -> None:
    with pytest.raises(UnprocessableError, match="no text"):
        extract(PLAIN_TEXT, b"  \n\n \t", max_pdf_pages=10)


def test_markdown_sections_follow_headings() -> None:
    text = (
        "Preamble before any heading.\n\n"
        "# Guide\n\nWelcome.\n\n"
        "## Install\n\nRun the installer.\n\n"
        "```bash\n# not a heading\npip install x\n```\n\n"
        "### Windows ###\n\nUse PowerShell.\n\n"
        "## Usage\n\nCall the API.\n\n"
        "# Appendix\n\n"
        "## Empty\n"
    )
    sections = extract_markdown(text)
    assert [(s.heading, s.text.splitlines()[0]) for s in sections] == [
        (None, "Preamble before any heading."),
        ("Guide", "Welcome."),
        ("Guide > Install", "Run the installer."),
        ("Guide > Install > Windows", "Use PowerShell."),
        ("Guide > Usage", "Call the API."),
    ]
    install = sections[2].text
    assert "# not a heading" in install  # a '#' line inside a code fence is code, not a heading
    assert all(s.page is None for s in sections)


def test_text_is_made_safe_for_the_database() -> None:
    sections = extract(PLAIN_TEXT, b"a\r\nb\rc\n\n\n\n\nd   ", max_pdf_pages=10).sections
    assert sections == [Section(text="a\nb\nc\n\nd")]


# ------------------------------------------------------------------------------- chunking


def _sentences(count: int) -> str:
    return " ".join(f"Sentence number {i} says something useful." for i in range(count))


def test_short_text_is_one_chunk() -> None:
    assert split_text("Just one short paragraph.", size=200, overlap=40) == [
        "Just one short paragraph."
    ]


def test_chunks_respect_size_and_overlap() -> None:
    text = _sentences(60)
    chunks = split_text(text, size=300, overlap=80)
    assert len(chunks) > 5
    assert all(len(chunk) <= 300 for chunk in chunks)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        # Each chunk starts with whole sentences taken from the end of the previous one.
        first_sentence = current.split(". ")[0] + "."
        assert first_sentence in previous
        assert current.startswith("Sentence number")
    # Nothing is lost: every sentence appears in some chunk.
    for i in range(60):
        assert any(f"Sentence number {i} says" in chunk for chunk in chunks)


def test_paragraph_boundaries_are_preferred() -> None:
    paragraph_a = "A" * 10 + " " + "word " * 30
    paragraph_b = "B" * 10 + " " + "word " * 30
    chunks = split_text(f"{paragraph_a}\n\n{paragraph_b}", size=200, overlap=0)
    assert chunks == [paragraph_a.strip(), paragraph_b.strip()]


def test_text_without_punctuation_splits_at_words() -> None:
    text = " ".join(f"w{i}" for i in range(500))
    chunks = split_text(text, size=100, overlap=20)
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert all(not chunk.startswith(" ") and not chunk.endswith(" ") for chunk in chunks)
    words = {w for chunk in chunks for w in chunk.split()}
    assert words == {f"w{i}" for i in range(500)}  # no word was cut


def test_a_giant_token_is_cut_to_size() -> None:
    chunks = split_text("start " + "x" * 450 + " end", size=200, overlap=0)
    assert all(len(chunk) <= 200 for chunk in chunks)
    assert "".join(chunks).count("x") == 450


def test_chunks_never_cross_pages_and_keep_metadata() -> None:
    sections = [
        Section(text=_sentences(20), page=1, heading="Intro"),
        Section(text="Short page two.", page=2, heading="Intro"),
        Section(text=_sentences(20), page=3, heading="Setup"),
    ]
    drafts = chunk_sections(sections, size=300, overlap=60)
    assert [d.ordinal for d in drafts] == list(range(len(drafts)))
    assert {d.page for d in drafts} == {1, 2, 3}
    page_two = [d for d in drafts if d.page == 2]
    assert [d.text for d in page_two] == ["Short page two."]  # no overlap from page one
    assert all(d.heading == "Setup" for d in drafts if d.page == 3)


def test_pdf_to_chunks_end_to_end() -> None:
    data = make_pdf([[f"Page {p} fact {i}." for i in range(30)] for p in (1, 2, 3)])
    extracted = extract(PDF, data, max_pdf_pages=10)
    drafts = chunk_sections(extracted.sections, size=200, overlap=40)
    for draft in drafts:
        assert draft.page is not None
        assert f"Page {draft.page} fact" in draft.text
        assert all(f"Page {other} fact" not in draft.text for other in {1, 2, 3} - {draft.page})


def test_overlap_larger_than_half_the_size_is_refused() -> None:
    with pytest.raises(ValueError, match="overlap"):
        chunk_sections([Section(text="x")], size=100, overlap=60)
    with pytest.raises(ValidationError, match="CHUNK_OVERLAP_CHARS"):
        make_settings(chunk_size_chars=400, chunk_overlap_chars=300)


# -------------------------------------------------------------------------------- storage


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


async def test_local_storage_round_trip(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = document_key(uuid.uuid4(), uuid.uuid4())
    assert not await storage.exists(key)
    await storage.put(key, b"hello")
    assert await storage.exists(key)
    assert await storage.get(key) == b"hello"
    await storage.delete(key)
    assert not await storage.exists(key)
    await storage.delete(key)  # deleting twice is fine
    assert _files(tmp_path) == []  # no temporary files left


@pytest.mark.parametrize("key", ["../escape", "/abs/path", "a/../../b", "a\\b", "", "a//b"])
async def test_local_storage_refuses_unsafe_keys(tmp_path: Path, key: str) -> None:
    storage = LocalStorage(tmp_path)
    with pytest.raises(ValueError, match="invalid storage key"):
        await storage.put(key, b"x")
