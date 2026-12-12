"""Shared fixtures.

Unit tests need nothing running. Tests marked ``integration`` need PostgreSQL and Qdrant
(``docker compose up -d``); they are skipped locally when those are unreachable, and
fail instead of skipping when ``REQUIRE_INTEGRATION=1`` (set in CI).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Environment, Settings, normalize_database_url
from app.main import create_app
from tests.fakes import FakeEmbedder

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DATABASE_URL = normalize_database_url(
    os.environ.get(
        "TEST_DATABASE_URL", "postgresql+asyncpg://copilot:copilot@127.0.0.1:5432/copilot_test"
    )
)
TEST_QDRANT_URL = os.environ.get("TEST_QDRANT_URL", "http://127.0.0.1:6333")
TEST_QDRANT_COLLECTION = "chunks_test"
# Nothing listens on port 1: connections are refused immediately.
UNREACHABLE_DATABASE_URL = "postgresql+asyncpg://copilot:copilot@127.0.0.1:1/none"
UNREACHABLE_QDRANT_URL = "http://127.0.0.1:1"
UNREACHABLE_LLM_URL = "http://127.0.0.1:1/v1"


def make_settings(**overrides: object) -> Settings:
    """Settings isolated from the developer's .env file and shell."""
    values: dict[str, object] = {
        "env": Environment.TEST,
        "database_url": UNREACHABLE_DATABASE_URL,
        "db_connect_timeout_s": 1.0,
        "ready_check_timeout_s": 2.0,
        "qdrant_url": UNREACHABLE_QDRANT_URL,
        "qdrant_collection": TEST_QDRANT_COLLECTION,
        "qdrant_timeout_s": 5,
        "llm_base_url": UNREACHABLE_LLM_URL,
        "llm_timeout_s": 5.0,
        "resume_indexing_on_startup": False,
        "maintenance_interval_s": 0,  # tests run the upkeep pass themselves
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def make_production_settings(**overrides: object) -> Settings:
    """Valid production settings (placeholder credentials; nothing is contacted)."""
    values: dict[str, object] = {
        "env": Environment.PRODUCTION,
        "database_url": "postgresql://u:p@127.0.0.1:1/prod",
        "cors_origins": ["https://copilot.vercel.app"],
        "google_client_id": "test-client-id.apps.googleusercontent.com",
        "google_client_secret": "test-client-secret",
        "google_redirect_uri": "https://api.example.com/api/v1/auth/google/callback",
        "qdrant_url": "https://qdrant.example.com:6333",
        "llm_base_url": "https://llm.example.com/v1",
        "storage_backend": "postgres",
        "files_database_url": "postgresql://u:p@127.0.0.1:1/files",
    }
    values.update(overrides)
    return make_settings(**values)


@pytest.fixture
def client() -> Iterator[TestClient]:
    """API client with no database behind it (for endpoints that do not need one)."""
    app = create_app(make_settings(), embedder=FakeEmbedder())
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# ---------------------------------------------------------------- integration (PostgreSQL)


async def _database_unreachable_reason(url: str) -> str | None:
    """None if the database accepts connections, otherwise a short reason."""
    engine = create_async_engine(url, connect_args={"timeout": 5})
    try:
        async with engine.connect():
            return None
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    finally:
        await engine.dispose()


def _alembic_config(database_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "app" / "db" / "migrations"))
    cfg.attributes["database_url"] = database_url
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return _alembic_config(TEST_DATABASE_URL)


@pytest.fixture(scope="session")
def migrated_database(alembic_config: Config) -> str:
    """A test database rebuilt from scratch with every migration applied."""
    reason = asyncio.run(_database_unreachable_reason(TEST_DATABASE_URL))
    if reason is not None:
        message = (
            "PostgreSQL test database not reachable. Run `docker compose up -d` "
            f"(or set TEST_DATABASE_URL). Cause: {reason}"
        )
        _integration_unavailable(message)
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")
    return TEST_DATABASE_URL


@pytest.fixture
async def db_engine(migrated_database: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(migrated_database)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def db_session(db_engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """A session whose changes are rolled back after each test."""
    async with db_engine.connect() as connection:
        transaction = await connection.begin()
        session = async_sessionmaker(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )()
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()


# ------------------------------------------- integration (the separate files database)

TEST_FILES_DATABASE_NAME = "copilot_files_test"


async def _prepare_files_database(url: str) -> str:
    """Create the files test database next to the app test database and empty it."""
    parts = urlsplit(url)
    files_url = urlunsplit(parts._replace(path=f"/{TEST_FILES_DATABASE_NAME}"))
    admin = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            found = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": TEST_FILES_DATABASE_NAME},
            )
            if not found:
                await conn.execute(text(f'CREATE DATABASE "{TEST_FILES_DATABASE_NAME}"'))
    finally:
        await admin.dispose()
    engine = create_async_engine(files_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DROP TABLE IF EXISTS stored_files"))
    finally:
        await engine.dispose()
    return files_url


@pytest.fixture(scope="session")
def files_database_url(migrated_database: str) -> str:
    """A second database for uploaded files (like the second Neon project in production)."""
    return os.environ.get("TEST_FILES_DATABASE_URL") or asyncio.run(
        _prepare_files_database(migrated_database)
    )


# -------------------------------------------------------------------- integration (Qdrant)


def _integration_unavailable(message: str) -> None:
    if os.environ.get("REQUIRE_INTEGRATION") == "1":
        pytest.fail(message)
    pytest.skip(message)


async def _reset_qdrant_collection(url: str) -> str | None:
    """Drop the test collection; None if Qdrant answers, otherwise a short reason."""
    client = AsyncQdrantClient(url=url, timeout=5)
    try:
        if await client.collection_exists(TEST_QDRANT_COLLECTION):
            await client.delete_collection(TEST_QDRANT_COLLECTION)
        return None
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"
    finally:
        await client.close()


@pytest.fixture(scope="session")
def qdrant_url() -> str:
    """A reachable Qdrant whose test collection starts empty in every test run."""
    reason = asyncio.run(_reset_qdrant_collection(TEST_QDRANT_URL))
    if reason is not None:
        _integration_unavailable(
            "Qdrant not reachable. Run `docker compose up -d` (or set TEST_QDRANT_URL). "
            f"Cause: {reason}"
        )
    return TEST_QDRANT_URL
