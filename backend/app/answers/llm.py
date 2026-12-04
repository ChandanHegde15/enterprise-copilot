"""Language-model providers (requirement R10: self-hosted, no third-party AI API).

The app talks to any OpenAI-compatible ``/chat/completions`` endpoint: Ollama locally, vLLM on
Modal in production. Every failure (unreachable, timeout, HTTP error, empty or malformed reply)
becomes :class:`LLMError`, which the answer service turns into the extractive fallback (R9).
"""

from __future__ import annotations

import re
from typing import Any, Protocol

import httpx

from app.core.config import Settings

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class LLMError(Exception):
    """The model could not produce a reply. ``reason`` is a short, loggable code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


class LLMProvider(Protocol):
    @property
    def model(self) -> str: ...

    async def complete_json(self, messages: list[dict[str, str]]) -> str:
        """The model's reply to a chat, asked for as a JSON object (raw text, unparsed)."""
        ...

    async def close(self) -> None: ...


class OpenAICompatibleLLM:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_s: float = 120.0,
        max_tokens: int = 1024,
        temperature: float = 0.1,
        extra_body: dict[str, Any] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            # Connecting should be quick; generating may take a while on a small GPU.
            timeout=httpx.Timeout(timeout_s, connect=min(5.0, timeout_s)),
            transport=transport,
        )
        self._model = model
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._extra_body = dict(extra_body or {})

    @classmethod
    def from_settings(cls, settings: Settings) -> OpenAICompatibleLLM:
        return cls(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key=settings.llm_api_key.get_secret_value(),
            timeout_s=settings.llm_timeout_s,
            max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_temperature,
            extra_body=settings.llm_extra_body,
        )

    @property
    def model(self) -> str:
        return self._model

    async def complete_json(self, messages: list[dict[str, str]]) -> str:
        body: dict[str, Any] = {
            **self._extra_body,
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        try:
            response = await self._client.post("chat/completions", json=body)
        except httpx.TimeoutException as exc:
            raise LLMError("timeout", type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise LLMError("unreachable", type(exc).__name__) from exc
        if response.status_code != 200:
            raise LLMError("http_error", f"status {response.status_code}")
        try:
            choice = response.json()["choices"][0]
            content = choice["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("bad_response", "unexpected response shape") from exc
        if not isinstance(content, str):
            raise LLMError("bad_response", "no text content")
        if choice.get("finish_reason") == "length":
            raise LLMError("truncated", "reply hit max_tokens")
        content = _THINK_BLOCK.sub("", content).strip()
        if not content:
            raise LLMError("empty_reply")
        return content

    async def close(self) -> None:
        await self._client.aclose()
