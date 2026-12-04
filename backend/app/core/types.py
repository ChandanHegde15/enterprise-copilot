"""Shared request field types."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

# Deliberately simple: one "@", no spaces, a dot in the domain. Real validation is that the
# person can sign in with this address; this only rejects obvious typos.
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(value: str) -> str:
    value = value.strip().lower()
    if not _EMAIL.fullmatch(value):
        raise ValueError("not a valid email address")
    return value


Email = Annotated[
    str, StringConstraints(min_length=3, max_length=320), AfterValidator(_normalize_email)
]
