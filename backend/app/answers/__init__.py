"""Grounded answers (Module 5). The shared model client lives on ``app.state.llm``."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.answers.llm import LLMProvider


def get_llm(request: Request) -> LLMProvider | None:
    """The model client, or ``None`` when LLM_ENABLED=false (extractive answers only)."""
    return request.app.state.llm


LLMDep = Annotated[LLMProvider | None, Depends(get_llm)]
