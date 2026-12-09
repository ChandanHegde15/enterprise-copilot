"""Download the search models into MODEL_CACHE_DIR (run at Docker build time).

``python -m app.download_models`` loads the dense and sparse models once (and the reranker
with ``--rerank``), so the server starts without downloading anything.
"""

from __future__ import annotations

import argparse

from app.core.config import Settings
from app.search.embeddings import Embedder, FastEmbedder


def warm_up(embedder: Embedder, *, rerank: bool) -> None:
    embedder.embed_documents(["warm-up"])
    embedder.sparse_documents(["warm-up"])
    if rerank:
        embedder.rerank("warm-up", ["warm-up"])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rerank", action="store_true", help="also download the reranker")
    args = parser.parse_args(argv)
    settings = Settings(_env_file=None, rerank_enabled=args.rerank)  # type: ignore[call-arg]
    warm_up(FastEmbedder(settings), rerank=args.rerank)
    print(f"models ready in {settings.model_cache_dir}")  # noqa: T201


if __name__ == "__main__":
    main()
