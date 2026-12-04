"""Indexing and hybrid search (Module 4). Shared objects live on ``app.state``."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.search.embeddings import Embedder
from app.search.indexing import Indexer
from app.search.vector_store import VectorStore


def get_embedder(request: Request) -> Embedder:
    return request.app.state.embedder


def get_vector_store(request: Request) -> VectorStore:
    return request.app.state.vector_store


def get_indexer(request: Request) -> Indexer:
    return request.app.state.indexer


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]
VectorStoreDep = Annotated[VectorStore, Depends(get_vector_store)]
IndexerDep = Annotated[Indexer, Depends(get_indexer)]
