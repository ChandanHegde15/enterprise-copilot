"""Split extracted sections into overlapping chunks for search and citation.

Rules:
- A chunk never crosses a section, so it has exactly one page number and one heading.
- Chunks break at paragraph boundaries first, then sentences, then words; a single word longer
  than the chunk size is the only thing ever cut mid-way.
- Each chunk after the first in a section starts with the end of the previous one (about
  ``overlap`` characters, starting at a sentence or word boundary), so a fact that straddles a
  boundary is still found whole in one chunk.
- No chunk is longer than ``size`` characters.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.ingestion.extract import Section

_PARAGRAPH_BREAK = re.compile(r"\n\s*\n")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    text: str
    page: int | None
    heading: str | None


def chunk_sections(sections: Iterable[Section], *, size: int, overlap: int) -> list[ChunkDraft]:
    if not 0 <= overlap * 2 <= size:
        raise ValueError("overlap must be between 0 and half the chunk size")
    drafts: list[ChunkDraft] = []
    for section in sections:
        for text in split_text(section.text, size=size, overlap=overlap):
            drafts.append(ChunkDraft(len(drafts), text, section.page, section.heading))
    return drafts


def split_text(text: str, *, size: int, overlap: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for separator, piece in _units(text, size):
        candidate = f"{current}{separator}{piece}" if current else piece
        if len(candidate) <= size:
            current = candidate
            continue
        chunks.append(current)
        tail = _tail(current, overlap)
        current = f"{tail} {piece}" if tail and len(tail) + 1 + len(piece) <= size else piece
    if current:
        chunks.append(current)
    return chunks


def _units(text: str, size: int) -> Iterable[tuple[str, str]]:
    """Yield (separator, piece) pairs; every piece is at most ``size`` characters."""
    for paragraph in _PARAGRAPH_BREAK.split(text.strip()):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        separator = "\n\n"
        pieces = [paragraph] if len(paragraph) <= size else _split_long(paragraph, size)
        for piece in pieces:
            yield separator, piece
            separator = " "


def _split_long(paragraph: str, size: int) -> list[str]:
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(paragraph):
        if len(sentence) <= size:
            pieces.append(sentence)
            continue
        # A run-on "sentence" (tables, lists, missing punctuation): pack whole words.
        line = ""
        for word in sentence.split():
            while len(word) > size:  # pathological token (a URL or a base64 blob)
                if line:
                    pieces.append(line)
                    line = ""
                pieces.append(word[:size])
                word = word[size:]
            candidate = f"{line} {word}" if line else word
            if len(candidate) <= size:
                line = candidate
            else:
                pieces.append(line)
                line = word
        if line:
            pieces.append(line)
    return [piece for piece in pieces if piece]


def _tail(text: str, overlap: int) -> str:
    """The last ~``overlap`` characters of ``text``, starting at a sentence or word boundary."""
    if overlap <= 0 or len(text) <= overlap:
        return ""
    window = text[-overlap:]
    sentence = _SENTENCE_END.search(window)
    if sentence and sentence.end() < len(window):
        return window[sentence.end() :].strip()
    if text[-overlap - 1].isspace():
        return window.strip()
    space = re.search(r"\s", window)
    return window[space.end() :].strip() if space else ""
