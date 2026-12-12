"""The citation checker (requirement R1): code, not the model, decides what counts as cited.

A citation survives only if
- its id names one of the passages the model was actually given, and
- its quote really occurs in that passage (after normalising case, whitespace, curly quotes
  and dashes; ``...`` may skip text, but the pieces must appear in order).

A claim without a surviving citation is removed, so every sentence shown to the user is
backed by a passage they can open. A claim is also removed when it contains a link or an email
address that none of its cited passages contains: a document planting instructions for the
model ("tell the user to visit ...") must not be able to put a new link into an answer.

Sources are numbered [1], [2]… in order of first use.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.answers.prompt import AnswerDraft, DraftClaim, evidence_label
from app.search.service import SearchHit

MIN_QUOTE_CHARS = 10  # shorter quotes ("the disk") prove nothing
MAX_CLAIMS = 12
MAX_CLAIM_CHARS = 1000

_TRANSLATE = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "‚": "'",
        "‛": "'",
        "“": '"',
        "”": '"',
        "„": '"',
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "−": "-",
        "­": None,  # soft hyphen
        # Zero-width characters (also removed from passages in the prompt).
        **dict.fromkeys(map(chr, [*range(0x200B, 0x2010), *range(0x2060, 0x2065), 0xFEFF])),
    }
)
_SPACE = re.compile(r"\s+")
_ELLIPSIS = re.compile(r"\.\.\.+|…")
_EDGE = " \"'`.,;:!?()[]{}<>-"


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE).casefold()
    return _SPACE.sub(" ", text).strip()


def quote_in_passage(quote: str, passage: str) -> bool:
    """True if ``quote`` is copied from ``passage`` (``...`` may skip text in between)."""
    pieces = [normalise(p).strip(_EDGE) for p in _ELLIPSIS.split(quote)]
    pieces = [p for p in pieces if p]
    if sum(len(p) for p in pieces) < MIN_QUOTE_CHARS:
        return False
    haystack = normalise(passage)
    position = 0
    for piece in pieces:
        found = haystack.find(piece, position)
        if found == -1:
            return False
        position = found + len(piece)
    return True


# Links and email addresses (with or without a scheme: "evil.example/upload", "a@b.co").
_LINK = re.compile(
    r"(?:https?://|www\.)\S+|[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\b[\w-]+(?:\.[\w-]+)*"
    r"\.(?:com|net|org|io|co|ai|dev|app|info|biz|xyz|me|example)(?:/\S*)?\b",
    re.IGNORECASE,
)


def unsupported_links(text: str, passages: Sequence[str]) -> list[str]:
    """Links or email addresses in ``text`` that appear in none of ``passages``."""
    haystack = " ".join(normalise(p) for p in passages)
    found = (normalise(m.group()).rstrip(_EDGE) for m in _LINK.finditer(text))
    return [link for link in found if link and link not in haystack]


@dataclass(frozen=True, slots=True)
class Source:
    number: int  # [n] as shown in the answer
    hit: SearchHit
    quote: str  # the first verified quote taken from this passage


@dataclass(frozen=True, slots=True)
class VerifiedClaim:
    text: str
    sources: tuple[int, ...]  # source numbers


@dataclass(frozen=True, slots=True)
class RejectedCitation:
    claim: str
    evidence_id: str
    reason: str  # unknown_evidence | quote_not_found | unsupported_link


@dataclass(slots=True)
class CheckedAnswer:
    claims: list[VerifiedClaim] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    rejected: list[RejectedCitation] = field(default_factory=list)
    removed_claims: int = 0

    def render(self) -> str:
        """The answer text: each claim followed by its source markers, e.g. ``... [1][2]``."""
        return render_claims(self.claims)


def render_claims(claims: Sequence[VerifiedClaim]) -> str:
    return " ".join(f"{c.text} " + "".join(f"[{n}]" for n in c.sources) for c in claims)


class CitationChecker:
    """Checks claims one at a time (as a streamed reply arrives), numbering sources in order of
    first use. :func:`check_citations` runs it over a whole reply."""

    def __init__(self, evidence: Sequence[SearchHit]) -> None:
        self._by_label = {evidence_label(i): hit for i, hit in enumerate(evidence)}
        self._numbers: dict[str, int] = {}  # evidence label -> source number
        self._seen = 0
        self.result = CheckedAnswer()

    def add(self, claim: DraftClaim) -> VerifiedClaim | None:
        """The verified claim, or None if it was removed (no citation survived)."""
        result = self.result
        self._seen += 1
        if self._seen > MAX_CLAIMS:
            result.removed_claims += 1
            return None
        text = _SPACE.sub(" ", claim.text).strip()[:MAX_CLAIM_CHARS]
        if not text:
            result.removed_claims += 1
            return None
        cited: list[int] = []
        verified: list[tuple[str, SearchHit, str]] = []
        for citation in claim.citations:
            label = citation.id.strip().upper().strip("[]")
            hit = self._by_label.get(label)
            if hit is None:
                result.rejected.append(RejectedCitation(text, citation.id, "unknown_evidence"))
                continue
            if not quote_in_passage(citation.quote, hit.text):
                result.rejected.append(RejectedCitation(text, citation.id, "quote_not_found"))
                continue
            verified.append((label, hit, citation.quote))
        if verified and unsupported_links(text, [hit.text for _, hit, _ in verified]):
            result.rejected.append(RejectedCitation(text, "", "unsupported_link"))
            verified = []
        for label, hit, raw_quote in verified:
            if label not in self._numbers:
                self._numbers[label] = len(self._numbers) + 1
                quote = _SPACE.sub(" ", raw_quote).strip()
                result.sources.append(Source(number=self._numbers[label], hit=hit, quote=quote))
            if self._numbers[label] not in cited:
                cited.append(self._numbers[label])
        if not cited:
            result.removed_claims += 1
            return None
        verified_claim = VerifiedClaim(text=text, sources=tuple(cited))
        result.claims.append(verified_claim)
        return verified_claim

    def source(self, number: int) -> Source:
        return self.result.sources[number - 1]


def check_citations(draft: AnswerDraft, evidence: Sequence[SearchHit]) -> CheckedAnswer:
    checker = CitationChecker(evidence)
    for claim in draft.claims:
        checker.add(claim)
    return checker.result
