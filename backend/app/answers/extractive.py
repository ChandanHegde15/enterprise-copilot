"""Extractive fallback (requirement R9): an answer built without the model.

When the model is unreachable, slow or returns nothing usable, the best passages are shown
instead: from each of the top passages (the first always; the others only if they share a
word with the question), the sentence that shares the most words with the question, quoted
word for word and cited. Every quote is copied from its passage, so the
fallback passes the same citation checker as a generated answer.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.answers.citations import CheckedAnswer, Source, VerifiedClaim
from app.search.service import SearchHit

MAX_PASSAGES = 3
MAX_SENTENCE_CHARS = 400
MIN_SENTENCE_CHARS = 25  # shorter fragments (headings) are joined to the next sentence

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"\w+")
# Common words that say nothing about the topic of a question.
_STOPWORD_TEXT = """
a about all am an and any are as at be been but by can could did do does for from get gets
had has have how i if in into is it its me my no not of on or our please should so tell than
that the their them there these they this those to was we were what when where which who whom
why will with would you your
"""
_STOPWORDS = frozenset(_STOPWORD_TEXT.split())


def _stem(word: str) -> str:
    """A rough English stem, so "opens"/"open" and "weekdays"/"weekday" match. Applied to the
    question and the passage alike, so it only has to be consistent, not correct."""
    if len(word) <= 3 or word.isdigit():
        return word
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            word = word[: -len(suffix)]
            break
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def _content_words(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.casefold()) if w not in _STOPWORDS}


def _shorten(sentence: str) -> str:
    if len(sentence) <= MAX_SENTENCE_CHARS:
        return sentence
    cut = sentence[:MAX_SENTENCE_CHARS]
    return cut[: cut.rfind(" ")] if " " in cut else cut


def _sentences(passage: str) -> list[str]:
    """Sentences, with short fragments such as headings ("Leave policy.") joined to the next."""
    sentences: list[str] = []
    pending = ""
    for part in _SENTENCE_END.split(passage):
        part = part.strip()
        if not part:
            continue
        part = f"{pending} {part}" if pending else part
        if len(part) < MIN_SENTENCE_CHARS:
            pending = part
            continue
        sentences.append(part)
        pending = ""
    if pending:
        if sentences:
            sentences[-1] = f"{sentences[-1]} {pending}"
        else:
            sentences.append(pending)
    return sentences


def _overlap(question_words: set[str], sentence: str) -> int:
    return len(question_words & _content_words(sentence))


def best_sentence(question: str, passage: str) -> str:
    """The passage sentence sharing the most words with the question (the first on a tie)."""
    wanted = _content_words(question)
    sentences = _sentences(passage)
    if not sentences:
        return ""
    return _shorten(max(sentences, key=lambda s: _overlap(wanted, s)))


def extractive_answer(question: str, evidence: Sequence[SearchHit]) -> CheckedAnswer:
    """The best sentence of the top passage, plus those of the next passages that share at
    least one word with the question (unrelated passages would only add noise)."""
    wanted = _content_words(question)
    result = CheckedAnswer()
    for rank, hit in enumerate(evidence[:MAX_PASSAGES]):
        sentence = best_sentence(question, hit.text)
        if not sentence or (rank > 0 and _overlap(wanted, sentence) == 0):
            continue
        number = len(result.sources) + 1
        result.sources.append(Source(number=number, hit=hit, quote=sentence))
        result.claims.append(VerifiedClaim(text=sentence, sources=(number,)))
    return result
