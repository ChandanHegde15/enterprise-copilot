"""Find complete claims in a JSON reply while the model is still writing it.

The model replies ``{"insufficient_evidence": false, "claims": [{...}, {...}]}``. As text
arrives, :class:`ClaimScanner` returns each claim object as soon as its closing brace has
arrived, so the claim can be checked and shown before the rest of the answer is written. The
complete reply is still parsed and checked as a whole at the end; that result is the one
saved, so a scanning mistake can never put an unchecked claim in the stored answer.
"""

from __future__ import annotations

import json
import re
from typing import Any

_CLAIMS_KEY = re.compile(r'"claims"\s*:\s*\[')


class ClaimScanner:
    def __init__(self) -> None:
        self._text = ""
        self._pos = -1  # position after "claims": [ ; -1 until found
        self._depth = 0
        self._start = -1  # start of the current claim object
        self._in_string = False
        self._escaped = False
        self._done = False  # the claims array has closed

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        """Add text; return the claim objects completed by it (as dicts)."""
        self._text += chunk
        if self._done:
            return []
        if self._pos < 0:
            # Skip a reasoning block some models write first.
            start = 0
            if "<think>" in self._text:
                end = self._text.find("</think>")
                if end < 0:
                    return []
                start = end + len("</think>")
            match = _CLAIMS_KEY.search(self._text, start)
            if match is None:
                return []
            self._pos = match.end()
        found: list[dict[str, Any]] = []
        text = self._text
        i = self._pos
        while i < len(text):
            char = text[i]
            if self._in_string:
                if self._escaped:
                    self._escaped = False
                elif char == "\\":
                    self._escaped = True
                elif char == '"':
                    self._in_string = False
            elif char == '"':
                self._in_string = True
            elif char == "{":
                if self._depth == 0:
                    self._start = i
                self._depth += 1
            elif char == "}":
                self._depth -= 1
                if self._depth == 0 and self._start >= 0:
                    try:
                        value = json.loads(text[self._start : i + 1])
                    except json.JSONDecodeError:
                        value = None
                    if isinstance(value, dict):
                        found.append(value)
                    self._start = -1
            elif char == "]" and self._depth == 0:
                self._done = True
                i += 1
                break
            i += 1
        self._pos = i
        return found

    @property
    def text(self) -> str:
        return self._text
