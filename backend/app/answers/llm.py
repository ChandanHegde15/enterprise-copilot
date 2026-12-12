"""Language-model providers (requirement R10: self-hosted, no third-party AI API).

The app talks to any OpenAI-compatible ``/chat/completions`` endpoint: Ollama locally, vLLM on
Modal in production. Every failure (unreachable, timeout, HTTP error, empty or malformed reply)
becomes :class:`LLMError`, which the answer service turns into the extractive fallback (R9).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import AsyncIterator
from typing import Any, Protocol

import httpx

from app.core.config import Settings

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_thinking(text: str) -> str:
    """Remove a reasoning block some models write before the reply."""
    return _THINK_BLOCK.sub("", text).strip()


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


class StreamingLLM(LLMProvider, Protocol):
    def stream_json(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        """The same reply as :meth:`complete_json`, as text pieces while it is written."""
        ...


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
        self._timeout_s = timeout_s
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

    def _body(self, messages: list[dict[str, str]], *, stream: bool) -> dict[str, Any]:
        return {
            **self._extra_body,
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature,
            "max_tokens": self._max_tokens,
            "response_format": {"type": "json_object"},
            "stream": stream,
        }

    async def stream_json(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        """Server-sent events (``data: {...}`` lines, then ``data: [DONE]``), as Ollama and
        vLLM send them. The whole reply must arrive within the timeout, as without streaming."""
        deadline = time.monotonic() + self._timeout_s
        produced = False
        finish: str | None = None
        try:
            async with self._client.stream(
                "POST", "chat/completions", json=self._body(messages, stream=True)
            ) as response:
                if response.status_code != 200:
                    raise LLMError("http_error", f"status {response.status_code}")
                async for line in response.aiter_lines():
                    if time.monotonic() > deadline:
                        raise LLMError("timeout", "reply took too long")
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        choice = json.loads(data)["choices"][0]
                    except (ValueError, KeyError, IndexError, TypeError) as exc:
                        raise LLMError("bad_response", "unexpected stream event") from exc
                    finish = choice.get("finish_reason") or finish
                    piece = (choice.get("delta") or {}).get("content") or ""
                    if isinstance(piece, str) and piece:
                        produced = True
                        yield piece
        except httpx.TimeoutException as exc:
            raise LLMError("timeout", type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise LLMError("unreachable", type(exc).__name__) from exc
        if finish == "length":
            raise LLMError("truncated", "reply hit max_tokens")
        if not produced:
            raise LLMError("empty_reply")

    async def complete_json(self, messages: list[dict[str, str]]) -> str:
        body = self._body(messages, stream=False)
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
        content = strip_thinking(content)
        if not content:
            raise LLMError("empty_reply")
        return content

    async def close(self) -> None:
        await self._client.aclose()
