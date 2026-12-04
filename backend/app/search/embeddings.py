"""Text models used for search: dense embeddings, BM25 sparse vectors and a reranker.

The rest of the app depends only on the ``Embedder`` protocol. ``FastEmbedder`` runs the
models with fastembed (ONNX on CPU, no GPU and no external API). Each model is loaded on first
use, so the API starts quickly and a server that never searches never loads the models.
All methods are synchronous and CPU-bound: call them from a worker thread.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.core.config import Settings


@dataclass(frozen=True, slots=True)
class SparseVector:
    """BM25 term weights: parallel lists of term ids and weights."""

    indices: list[int]
    values: list[float]


class Embedder(Protocol):
    @property
    def dense_size(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...

    def sparse_documents(self, texts: Sequence[str]) -> list[SparseVector]: ...

    def sparse_query(self, text: str) -> SparseVector: ...

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        """Relevance score of each text for the query (higher is better)."""
        ...


# Output size of the supported dense models (checked again against the loaded model).
_DENSE_SIZES = {
    "BAAI/bge-small-en-v1.5": 384,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
    "BAAI/bge-base-en-v1.5": 768,
}


class FastEmbedder:
    """fastembed models, loaded once per process on first use (thread-safe)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._dense: Any = None
        self._sparse: Any = None
        self._reranker: Any = None

    @property
    def dense_size(self) -> int:
        try:
            return _DENSE_SIZES[self._settings.dense_model]
        except KeyError:
            raise ValueError(f"unsupported DENSE_MODEL: {self._settings.dense_model}") from None

    def _options(self) -> dict[str, Any]:
        cache_dir = Path(self._settings.model_cache_dir)
        cache_dir.mkdir(parents=True, exist_ok=True)
        return {"cache_dir": str(cache_dir), "threads": self._settings.model_threads}

    def _dense_model(self) -> Any:
        with self._lock:
            if self._dense is None:
                from fastembed import TextEmbedding

                self._dense = TextEmbedding(self._settings.dense_model, **self._options())
            return self._dense

    def _sparse_model(self) -> Any:
        with self._lock:
            if self._sparse is None:
                from fastembed import SparseTextEmbedding

                self._sparse = SparseTextEmbedding(self._settings.sparse_model, **self._options())
            return self._sparse

    def _rerank_model(self) -> Any:
        with self._lock:
            if self._reranker is None:
                from fastembed.rerank.cross_encoder import TextCrossEncoder

                self._reranker = TextCrossEncoder(self._settings.rerank_model, **self._options())
            return self._reranker

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        batch = self._settings.embed_batch_size
        return [v.tolist() for v in self._dense_model().embed(list(texts), batch_size=batch)]

    def embed_query(self, text: str) -> list[float]:
        # query_embed adds the instruction prefix the bge models expect for queries.
        return next(iter(self._dense_model().query_embed(text))).tolist()

    def sparse_documents(self, texts: Sequence[str]) -> list[SparseVector]:
        batch = self._settings.embed_batch_size
        return [_sparse(v) for v in self._sparse_model().embed(list(texts), batch_size=batch)]

    def sparse_query(self, text: str) -> SparseVector:
        return _sparse(next(iter(self._sparse_model().query_embed(text))))

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        return [float(s) for s in self._rerank_model().rerank(query, list(texts))]


def _sparse(embedding: Any) -> SparseVector:
    return SparseVector(
        indices=[int(i) for i in embedding.indices], values=[float(v) for v in embedding.values]
    )
