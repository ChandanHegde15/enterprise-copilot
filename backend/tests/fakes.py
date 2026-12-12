"""A fast, deterministic stand-in for the real models (no downloads, no ONNX)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from collections.abc import AsyncIterator, Callable, Sequence

from app.connectors.github import GitHubError, RepoFile, RepoInfo, Snapshot, git_blob_sha
from app.search.embeddings import SparseVector

_WORD = re.compile(r"\w+")
DENSE_SIZE = 384  # same as bge-small, so the fake and the real models can share a collection


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _hash(word: str, modulo: int) -> int:
    return int.from_bytes(hashlib.blake2b(word.encode(), digest_size=8).digest(), "big") % modulo


class FakeEmbedder:
    """Bag-of-words vectors: texts that share words are close, as with a real model."""

    dense_size = DENSE_SIZE

    def __init__(self) -> None:
        self.fail_next = 0  # number of upcoming embed_documents calls that raise

    def _dense(self, text: str) -> list[float]:
        vector = [0.0] * DENSE_SIZE
        vector[0] = 0.01  # never the zero vector (cosine needs a length)
        for word in _words(text):
            vector[1 + _hash(word, DENSE_SIZE - 1)] += 1.0
        norm = math.sqrt(sum(v * v for v in vector))
        return [v / norm for v in vector]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError("simulated model failure")
        return [self._dense(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._dense(text)

    def _sparse(self, text: str) -> SparseVector:
        counts = Counter(_hash(w, 2**31) for w in _words(text))
        indices = sorted(counts)
        return SparseVector(indices=indices, values=[float(counts[i]) for i in indices])

    def sparse_documents(self, texts: Sequence[str]) -> list[SparseVector]:
        return [self._sparse(t) for t in texts]

    def sparse_query(self, text: str) -> SparseVector:
        return self._sparse(text)

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        wanted = set(_words(query))
        return [float(len(wanted & set(_words(t)))) for t in texts]


# ------------------------------------------------------------------------ language model

_EVIDENCE = re.compile(r'<evidence id="(E\d+)"[^>]*>\n(.*?)\n</evidence>', re.DOTALL)


def evidence_in(messages: list[dict[str, str]]) -> dict[str, str]:
    """The passages shown to the model, by label (``{"E1": text, ...}``)."""
    return dict(_EVIDENCE.findall(messages[-1]["content"]))


def cite_first_passage(messages: list[dict[str, str]]) -> str:
    """A well-behaved reply: one claim quoting the first sentence of passage E1."""
    text = evidence_in(messages)["E1"]
    quote = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0][:200]
    return json.dumps(
        {
            "insufficient_evidence": False,
            "claims": [
                {
                    "text": f"According to the documents: {quote}",
                    "citations": [{"id": "E1", "quote": quote}],
                }
            ],
        }
    )


STREAM_PIECE_CHARS = 7


class FakeLLM:
    """Records every chat and replies with ``reply`` (a string, or a function of the chat)."""

    def __init__(
        self,
        reply: str | Callable[[list[dict[str, str]]], str] = cite_first_passage,
        *,
        error: Exception | None = None,
        model: str = "fake-model",
    ) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[list[dict[str, str]]] = []
        self.streamed = 0  # replies sent through stream_json
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    async def complete_json(self, messages: list[dict[str, str]]) -> str:
        self.calls.append(messages)
        if self.error is not None:
            raise self.error
        return self.reply(messages) if callable(self.reply) else self.reply

    async def stream_json(self, messages: list[dict[str, str]]) -> AsyncIterator[str]:
        """The same reply in small pieces, as a streaming model server sends it."""
        reply = await self.complete_json(messages)
        self.streamed += 1
        for start in range(0, len(reply), STREAM_PIECE_CHARS):
            yield reply[start : start + STREAM_PIECE_CHARS]

    async def close(self) -> None:
        return None


# ------------------------------------------------------------------------------- GitHub


class FakeGitHub:
    """An in-memory public repository with named commits.

    ``commits`` maps a commit SHA to its files (path → bytes); ``refs`` maps branch names to
    commit SHAs. Every download is recorded in ``fetched`` so tests can check that only the
    changed files were downloaded.
    """

    def __init__(self, owner: str = "acme", name: str = "handbook") -> None:
        self.owner, self.name = owner, name
        self.private = False
        self.commits: dict[str, dict[str, bytes]] = {}
        self.refs: dict[str, str] = {}
        self.fetched: list[str] = []
        self.error: Exception | None = None  # raised by snapshot() when set
        self.corrupt: set[str] = set()  # paths whose download does not match the blob SHA
        self._counter = 0

    def commit(self, files: dict[str, bytes], branch: str = "main") -> str:
        """Record a new commit on ``branch`` and return its SHA."""
        self._counter += 1
        sha = hashlib.sha1(f"commit-{self._counter}".encode(), usedforsecurity=False).hexdigest()
        self.commits[sha] = dict(files)
        self.refs[branch] = sha
        return sha

    def _check(self, owner: str, name: str) -> None:

        if (owner, name) != (self.owner, self.name):
            raise GitHubError("Repository not found.", reason="not_found")

    async def repository(self, owner: str, name: str) -> RepoInfo:

        self._check(owner, name)
        return RepoInfo(owner=owner, name=name, default_branch="main", private=self.private)

    async def snapshot(self, owner: str, name: str, ref: str) -> Snapshot:

        self._check(owner, name)
        if self.error is not None:
            raise self.error
        sha = self.refs.get(ref, ref)
        if sha not in self.commits:
            raise GitHubError(f"Branch, tag or commit '{ref}' not found.", reason="not_found")
        files = [
            RepoFile(path=path, blob_sha=git_blob_sha(data), size=len(data))
            for path, data in sorted(self.commits[sha].items())
        ]
        return Snapshot(commit_sha=sha, files=files)

    async def fetch(self, owner: str, name: str, commit_sha: str, path: str) -> bytes:
        self._check(owner, name)
        self.fetched.append(path)
        data = self.commits[commit_sha][path]
        return data + b"tampered" if path in self.corrupt else data

    async def close(self) -> None:
        return None
