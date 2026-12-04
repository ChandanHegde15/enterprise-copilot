"""The citation checker (requirement R1): code, not the model, decides what counts as cited.

A citation survives only if
- its id names one of the passages the model was actually given, and
- its quote really occurs in that passage (after normalising case, whitespace, curly quotes
  and dashes; ``...`` may skip text, but the pieces must appear in order).

A claim without a surviving citation is removed, so every sentence shown to the user is
backed by a passage they can open. Sources are numbered [1], [2]… in order of first use.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.answers.prompt import AnswerDraft, evidence_label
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
    reason: str  # unknown_evidence | quote_not_found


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


def check_citations(draft: AnswerDraft, evidence: Sequence[SearchHit]) -> CheckedAnswer:
    by_label = {evidence_label(i): hit for i, hit in enumerate(evidence)}
    result = CheckedAnswer()
    numbers: dict[str, int] = {}  # evidence label -> source number

    for claim in draft.claims[:MAX_CLAIMS]:
        text = _SPACE.sub(" ", claim.text).strip()[:MAX_CLAIM_CHARS]
        if not text:
            result.removed_claims += 1
            continue
        cited: list[int] = []
        for citation in claim.citations:
            label = citation.id.strip().upper().strip("[]")
            hit = by_label.get(label)
            if hit is None:
                result.rejected.append(RejectedCitation(text, citation.id, "unknown_evidence"))
                continue
            if not quote_in_passage(citation.quote, hit.text):
                result.rejected.append(RejectedCitation(text, citation.id, "quote_not_found"))
                continue
            if label not in numbers:
                numbers[label] = len(numbers) + 1
                quote = _SPACE.sub(" ", citation.quote).strip()
                result.sources.append(Source(number=numbers[label], hit=hit, quote=quote))
            if numbers[label] not in cited:
                cited.append(numbers[label])
        if cited:
            result.claims.append(VerifiedClaim(text=text, sources=tuple(cited)))
        else:
            result.removed_claims += 1
    result.removed_claims += max(0, len(draft.claims) - MAX_CLAIMS)
    return result
