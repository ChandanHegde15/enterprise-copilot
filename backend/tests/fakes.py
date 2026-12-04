"""A fast, deterministic stand-in for the real models (no downloads, no ONNX)."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence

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
