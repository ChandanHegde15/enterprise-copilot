"""Extractive answers (requirement R9): an answer built without the model.

Used when no model is configured (the public site) or the model is unreachable, slow or
returns nothing usable. The answer is made of whole sentences copied word for word from the
best passages, each cited, so it passes the same checks as a generated answer:

1. Passages are split into sentences. A line break inside a paragraph is not a sentence end
   (documents wrap their lines); a blank line, a list item or a heading is. Markdown heading
   lines are left out (the citation shows the heading).
2. Each sentence is scored by the question words it contains (word endings ignored). The best
   sentence leads; up to two more are added only if they are nearly as relevant **and** cover
   question words the earlier ones did not (so "and can I carry days over?" gets its own
   sentence, while a sentence that merely repeats a word is left out). A sentence right next to
   one already chosen, in the same paragraph, needs only half the score (it is usually its
   context: "Core hours are 10:00 to 15:00." before "Outside core hours…"). A question about a code
   ("SEC-401") only gets sentences that mention it. If the question asks for a number and no
   chosen sentence has one, the top-ranked passage's best sentence with a number is added.
3. :func:`covers_question` decides whether to answer at all: if a large share of the
   question's words appear in none of the passages ("bonus", "referring"), the documents do
   not cover the question and the answer is "not enough evidence", not unrelated sentences.

For a follow-up ("and for part-timers?") the caller passes the combined question as
``question`` and the follow-up's own words as ``focus``, which count three times.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from app.answers.citations import CheckedAnswer, Source, VerifiedClaim
from app.search.service import SearchHit

MAX_PASSAGES = 4
MAX_SENTENCES = 3
MAX_SENTENCE_CHARS = 400
MIN_SENTENCE_CHARS = 25  # shorter fragments (headings) are joined to the next sentence
# Below this share of the question's words found in the passages, the question is declined.
MIN_COVERAGE = 0.6
# A further sentence must score at least this share of the best one.
FOLLOWING_SENTENCE_SHARE = 0.7
# A sentence next to a chosen one (its context) needs this share of the best one's score.
NEIGHBOUR_SHARE = 0.5
ELLIPSIS = "…"

# Paragraph breaks: a blank line, or a new line that starts a list item or a heading.
_BLOCK_BREAK = re.compile(r"\n\s*\n|\n(?=[ \t]*(?:[-*•]|\d+[.)]|#{1,6})\s)")
_MARKDOWN_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t][^\n]*(?:\n|$)", re.MULTILINE)
# A sentence ends at . ! ? followed by space and something that can start a sentence.
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]?\s+(?=[\"'(\[]?[A-Z0-9#*•-])")
_SPACE = re.compile(r"\s+")
_WORD = re.compile(r"\w+")
_ENDS_SENTENCE = re.compile(r"[.!?:;)\"'”’]$")
# Common words, and words that only shape a question ("how many", "tell me"), say nothing
# about its topic.
_STOPWORD_TEXT = """
a about all am an and any are as at be been but by can could did do does for from get gets
had has have how i if in into is it its me my no not of on or our please should so tell than
that the their them there these they this those to was we were what when where which who whom
why will with would you your many much often also just need know give explain show us
must may might shall long far quick quickly soon
"""
_STOPWORDS = frozenset(_STOPWORD_TEXT.split())
_MIN_PREFIX = 4  # "time" matches "timer", "employ" matches "employee"
# Questions whose answer is a number, a time or a duration.
_QUANTITY = re.compile(r"^\s*(?:how (?:many|much|long|often|far)|when|what time)\b", re.I)
_NUMBER = re.compile(
    r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|"
    r"hundred|once|twice)\b",
    re.IGNORECASE,
)
# Codes and identifiers ("SEC-401", "E4021"): a word with a digit.
_IDENTIFIER = re.compile(r"\b\w*\d\w*\b")


def _stem(word: str) -> str:
    """A rough English stem, so "opens"/"open", "carried"/"carry" and "weekdays"/"weekday"
    match. Applied to the question and the passage alike, so it only has to be consistent."""
    if len(word) <= 3 or word.isdigit():
        return word
    if word.endswith(("ied", "ies")) and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            word = word[: -len(suffix)]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def content_words(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.casefold()) if w not in _STOPWORDS}


def _matches(word: str, words: set[str]) -> bool:
    if word in words:
        return True
    if len(word) < _MIN_PREFIX:
        return False
    return any(
        len(other) >= _MIN_PREFIX and (other.startswith(word) or word.startswith(other))
        for other in words
    )


def _found(wanted: Iterable[str], words: set[str]) -> set[str]:
    return {w for w in wanted if _matches(w, words)}


def _shorten(sentence: str) -> str:
    if len(sentence) <= MAX_SENTENCE_CHARS:
        return sentence
    cut = sentence[:MAX_SENTENCE_CHARS]
    return cut[: cut.rfind(" ")] if " " in cut else cut


def _paragraph_sentences(passage: str) -> list[tuple[int, str]]:
    """(paragraph number, sentence) pairs; see :func:`sentences`."""
    result: list[tuple[int, str]] = []
    pending = ""  # a heading or other short fragment, waiting for the next sentence
    for paragraph, block in enumerate(_BLOCK_BREAK.split(_MARKDOWN_HEADING.sub("\n", passage))):
        for part in _SENTENCE_END.split(_SPACE.sub(" ", block).strip()):
            part = part.strip()
            if not part:
                continue
            part = f"{pending} {part}" if pending else part
            if len(part) < MIN_SENTENCE_CHARS:
                pending = part
                continue
            result.append((paragraph, part))
            pending = ""
    if pending:
        if result:
            result[-1] = (result[-1][0], f"{result[-1][1]} {pending}")
        else:
            result.append((0, pending))
    return result


def sentences(passage: str) -> list[str]:
    """Whole sentences, with short fragments such as headings ("Leave policy.") joined to the
    next. Line breaks inside a paragraph become spaces."""
    return [sentence for _, sentence in _paragraph_sentences(passage)]


def best_sentence(question: str, passage: str) -> str:
    """The passage sentence sharing the most words with the question (the first on a tie)."""
    wanted = content_words(question)
    found = sentences(passage)
    if not found:
        return ""
    return _shorten(max(found, key=lambda s: len(_found(wanted, content_words(s)))))


def covers_question(question: str, evidence: Sequence[SearchHit]) -> bool:
    """False if too many of the question's words appear in none of the passages."""
    wanted = content_words(question)
    if not wanted:
        return bool(evidence)
    words: set[str] = set()
    for hit in evidence:
        words |= content_words(hit.text)
    return len(_found(wanted, words)) / len(wanted) >= MIN_COVERAGE


@dataclass(frozen=True, slots=True)
class _Candidate:
    score: int
    rank: int  # passage rank in the evidence
    position: int  # sentence position in the passage
    paragraph: int  # paragraph number in the passage
    text: str
    covers: frozenset[str]
    cut: bool  # shortened to MAX_SENTENCE_CHARS
    focus: int  # follow-up words matched


def _identifiers(text: str) -> set[str]:
    return {w.casefold() for w in _IDENTIFIER.findall(text) if not w.isdigit() or len(w) >= 3}


def _display(text: str, *, first: bool, last: bool) -> str:
    """Mark a sentence cut by the passage's edges (or shortened), so it does not read as
    complete."""
    shown = text
    if first and shown[:1].islower():
        shown = ELLIPSIS + shown
    if last and not _ENDS_SENTENCE.search(shown):
        shown = shown + ELLIPSIS
    return shown


def extractive_answer(
    question: str, evidence: Sequence[SearchHit], *, focus: str | None = None
) -> CheckedAnswer:
    """Up to three cited sentences from the top passages; empty if none matches."""
    wanted = content_words(question)
    focus_words = content_words(focus) if focus else set()
    candidates: list[_Candidate] = []
    for rank, hit in enumerate(evidence[:MAX_PASSAGES]):
        for position, (paragraph, sentence) in enumerate(_paragraph_sentences(hit.text)):
            words = content_words(sentence)
            covers = _found(wanted | focus_words, words)
            focus_score = len(_found(focus_words, words))
            score = len(_found(wanted, words)) + 2 * focus_score
            if score:
                text = _shorten(sentence)
                candidates.append(
                    _Candidate(
                        score,
                        rank,
                        position,
                        paragraph,
                        text,
                        frozenset(covers),
                        text != sentence,
                        focus_score,
                    )
                )
    if not candidates:
        return CheckedAnswer()
    # A follow-up's answer is about the follow-up's own words first.
    candidates.sort(key=lambda c: (-c.focus, -c.score, c.rank, c.position))
    codes = _identifiers(question)

    best = candidates[0]
    threshold = max(min(2, best.score), math.ceil(FOLLOWING_SENTENCE_SHARE * best.score))
    neighbour_threshold = max(min(2, best.score), math.ceil(NEIGHBOUR_SHARE * best.score))
    picked = [best]
    covered = set(best.covers)
    for candidate in candidates[1:]:
        if len(picked) == MAX_SENTENCES:
            break
        neighbour = any(
            p.rank == candidate.rank
            and p.paragraph == candidate.paragraph
            and abs(p.position - candidate.position) == 1
            for p in picked
        )
        if neighbour:
            if candidate.score < neighbour_threshold:
                continue
        elif candidate.score < threshold or not (candidate.covers - covered):
            continue
        # A question about a code ("SEC-401") is not answered by a sentence about another one.
        if codes and not codes & _identifiers(candidate.text):
            continue
        if any(candidate.text == p.text for p in picked):
            continue
        picked.append(candidate)
        covered |= candidate.covers
    # Search ranks passages by meaning, which word counts cannot see: if the question asks for
    # a number and no chosen sentence has one, add the top passage's best sentence with one.
    if (
        len(picked) < MAX_SENTENCES
        and _QUANTITY.match(focus or question)
        and not any(_NUMBER.search(p.text) for p in picked)
    ):
        top = next(
            (
                c
                for c in candidates
                if c.rank == 0 and c not in picked and _NUMBER.search(c.text) and c.score >= 2
            ),
            None,
        )
        if top is not None:
            picked.append(top)
    # Read in document order within the best passage, which comes first. A follow-up's answer
    # starts with the sentence about the follow-up.
    if focus_words:
        picked[1:] = sorted(picked[1:], key=lambda c: (c.rank, c.position))
    else:
        picked.sort(key=lambda c: (c.rank != best.rank, c.rank, c.position))

    result = CheckedAnswer()
    numbers: dict[int, int] = {}  # passage rank -> source number
    for candidate in picked:
        hit = evidence[candidate.rank]
        if candidate.rank not in numbers:
            numbers[candidate.rank] = len(numbers) + 1
            result.sources.append(
                Source(number=numbers[candidate.rank], hit=hit, quote=candidate.text)
            )
        count = len(sentences(hit.text))
        shown = _display(
            candidate.text,
            first=candidate.position == 0,
            last=candidate.cut or candidate.position == count - 1,
        )
        result.claims.append(VerifiedClaim(text=shown, sources=(numbers[candidate.rank],)))
    return result
