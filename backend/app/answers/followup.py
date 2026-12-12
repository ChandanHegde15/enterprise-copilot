"""Follow-up questions: "and for part-timers?" after "How many days of leave do I get?".

A follow-up on its own finds the wrong passages (or none), so it is searched for together with
the conversation's previous search text. This is a rule, not a model call, so it also works
on a server without a model and costs no time:

- the question starts like a continuation ("and…", "what about…", "also…"), or
- it is a bare topic without a question word ("part-timers?", "London?"), or
- it is short and refers back ("does **that** apply to interns?").

Anything else is a new question and is searched for as it is. The previous search text is
carried forward, so a chain of follow-ups keeps its topic; it is capped in length.
"""

from __future__ import annotations

import re

from app.answers.extractive import content_words

MAX_QUERY_CHARS = 600
_CONTINUATION = re.compile(
    r"^\s*(?:and|or|but|also|plus|then|so|what about|how about|what if|same for)\b",
    re.IGNORECASE,
)
_QUESTION_START = re.compile(
    r"^\s*(?:what|how|who|whom|whose|when|where|which|why|is|are|am|can|could|do|does|did|"
    r"should|will|would|may|must|have|has|tell|list|explain|describe|show|give)\b",
    re.IGNORECASE,
)
MAX_BARE_TOPIC_WORDS = 3
MAX_REFERRING_WORDS = 4
_REFERS_BACK = re.compile(
    r"\b(?:it|its|that|this|those|these|they|them|their|there|ones?|same)\b", re.IGNORECASE
)


def is_follow_up(question: str) -> bool:
    words = content_words(question)
    if _CONTINUATION.match(question):
        return True
    if len(words) <= MAX_BARE_TOPIC_WORDS and not _QUESTION_START.match(question):
        return True
    return len(words) <= MAX_REFERRING_WORDS and bool(_REFERS_BACK.search(question))


def search_text(question: str, previous: str | None) -> str:
    """What to search for: the question, or the previous search text plus the follow-up."""
    if not previous or not is_follow_up(question):
        return question
    combined = f"{previous.strip()} {question.strip()}"
    if len(combined) <= MAX_QUERY_CHARS:
        return combined
    # Keep the follow-up whole and the end of the earlier text (its latest part).
    room = MAX_QUERY_CHARS - len(question) - 1
    return f"{previous.strip()[-room:]} {question.strip()}" if room > 0 else question
