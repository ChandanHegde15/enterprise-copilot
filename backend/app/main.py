"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.answers.llm import LLMProvider, OpenAICompatibleLLM
from app.api import (
    auth,
    browser_answers,  # noqa: F401  (adds its routes to the conversations router)
    conversations,
    documents,
    health,
    invites,
    search,
    sources,
    usage,
    workspaces,
)
from app.auth.google import GoogleOAuth
from app.connectors.github import GitHubAPI, GitHubClient
from app.connectors.sync import SourceSyncer
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import request_context_middleware
from app.db.session import create_engine, create_session_factory
from app.maintenance import Maintenance
from app.search.embeddings import Embedder, FastEmbedder
from app.search.indexing import Indexer
from app.search.vector_store import VectorStore
from app.storage import LocalStorage, Storage
from app.storage.postgres import PostgresStorage

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    embedder: Embedder | None = None,
    llm: LLMProvider | None = None,
    github: GitHubClient | None = None,
) -> FastAPI:
    """Build the API. ``embedder``, ``llm`` and ``github`` replace the real services (tests
    use fakes)."""
    settings = settings or get_settings()
    embedder = embedder or FastEmbedder(settings)
    github = github or GitHubAPI(settings)
    if llm is None and settings.llm_enabled:
        llm = OpenAICompatibleLLM.from_settings(settings)
    configure_logging(settings.log_level, json_output=settings.is_production)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        # Models load on first use; Qdrant is contacted on first use (startup never waits).
        vector_store = VectorStore.from_settings(settings, embedder.dense_size)
        app.state.vector_store = vector_store
        app.state.indexer = Indexer(app.state.session_factory, embedder, vector_store, settings)
        app.state.syncer = SourceSyncer(
            app.state.session_factory,
            github,
            app.state.storage,
            vector_store,
            app.state.indexer,
            settings,
        )
        resume: asyncio.Task[int] | None = None
        if settings.resume_indexing_on_startup:
            resume = asyncio.create_task(app.state.indexer.resume_unfinished())
        # Module 12: purge deleted workspaces and run automatic syncs in the background.
        app.state.maintenance = Maintenance(
            app.state.session_factory, app.state.storage, vector_store, app.state.syncer, settings
        )
        upkeep: asyncio.Task[None] | None = None
        if settings.maintenance_interval_s > 0:
            upkeep = asyncio.create_task(app.state.maintenance.run_forever())
        logger.info("startup", extra={"env": settings.env.value, "version": settings.app_version})
        try:
            yield
        finally:
            if resume is not None and not resume.done():
                resume.cancel()
            if upkeep is not None:
                upkeep.cancel()
            await app.state.storage.close()
            await vector_store.close()
            await github.close()
            if llm is not None:
                await llm.close()
            await engine.dispose()
            logger.info("shutdown")

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
        # Interactive docs are useful locally; not exposed publicly in production.
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.google_oauth = GoogleOAuth(settings)
    app.state.storage = make_storage(settings)
    app.state.embedder = embedder
    app.state.llm = llm if settings.llm_enabled else None  # None: extractive answers only
    app.state.github = github
    # Signs the tickets of answers written by a visitor's own model (Module 11).
    app.state.answer_token_secret = (
        settings.answer_token_secret.get_secret_value().encode() or secrets.token_bytes(32)
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Requested-With", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.middleware("http")(request_context_middleware)
    register_error_handlers(app)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(workspaces.router)
    app.include_router(invites.router)
    app.include_router(invites.join_router)
    app.include_router(documents.router)
    app.include_router(sources.router)
    app.include_router(search.router)
    app.include_router(conversations.router)
    app.include_router(usage.router)
    return app


def make_storage(settings: Settings) -> Storage:
    if settings.storage_backend == "postgres":
        return PostgresStorage.from_url(
            settings.files_database_url, connect_timeout_s=settings.db_connect_timeout_s
        )
    return LocalStorage(settings.storage_dir)
