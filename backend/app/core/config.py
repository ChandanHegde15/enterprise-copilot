"""Application settings, loaded from environment variables (and a local .env file)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LOCAL_DATABASE_URL = "postgresql+asyncpg://copilot:copilot@127.0.0.1:5432/copilot"
# Must match the redirect URI registered for the Google OAuth client exactly.
LOCAL_GOOGLE_REDIRECT_URI = "http://127.0.0.1:8000/api/v1/auth/google/callback"
LOCAL_QDRANT_URL = "http://127.0.0.1:6333"
LOCAL_LLM_BASE_URL = "http://127.0.0.1:11434/v1"  # Ollama's OpenAI-compatible API
# <repository>/.cache/models: new downloads stay out of the user profile (and off drive C:).
DEFAULT_MODEL_CACHE_DIR = Path(__file__).resolve().parents[3] / ".cache" / "models"


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    PRODUCTION = "production"


def normalize_database_url(url: str) -> str:
    """Return a SQLAlchemy URL that uses the asyncpg driver.

    Hosted providers (Neon, Render, Heroku-style) hand out ``postgres://`` or
    ``postgresql://`` URLs with libpq query parameters such as ``sslmode=require``.
    asyncpg does not understand ``sslmode``/``channel_binding``; it takes ``ssl``.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme
    if scheme in ("postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"):
        scheme = "postgresql+asyncpg"
    if scheme != "postgresql+asyncpg":
        raise ValueError("DATABASE_URL must be a PostgreSQL URL")

    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "sslmode":
            if value in ("require", "verify-ca", "verify-full", "prefer"):
                query.append(("ssl", value))
            # sslmode=disable -> asyncpg default (no ssl); drop the parameter
        elif key == "channel_binding":
            continue  # libpq-only option
        else:
            query.append((key, value))
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Enterprise Copilot"
    app_version: str = "0.1.0"
    env: Environment = Environment.LOCAL
    log_level: str = "INFO"

    database_url: str = LOCAL_DATABASE_URL
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_connect_timeout_s: float = Field(default=5.0, gt=0)
    ready_check_timeout_s: float = Field(default=3.0, gt=0)

    # Comma-separated list in the environment, e.g. "http://localhost:3000,https://x.vercel.app"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    # Google Sign-In (OpenID Connect, authorization code flow with PKCE).
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_uri: str = LOCAL_GOOGLE_REDIRECT_URI
    # Where the browser goes after a successful login (the frontend, once it exists).
    post_login_redirect_url: str = "/api/v1/auth/me"

    # Server-side sessions: the browser holds a random token in an httpOnly cookie.
    session_cookie_name: str = "ec_session"
    session_ttl_hours: int = Field(default=168, ge=1, le=24 * 30)
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # Original uploaded files. "local": a folder (development, git-ignored). "postgres": a
    # table in a separate database, FILES_DATABASE_URL (production: a second Neon project).
    storage_backend: Literal["local", "postgres"] = "local"
    storage_dir: str = "data/uploads"
    files_database_url: str = ""
    # Total size of uploaded files per workspace (repository files are not stored).
    workspace_storage_mb: int = Field(default=50, ge=1, le=10_000)
    max_upload_mb: int = Field(default=20, ge=1, le=200)
    max_pdf_pages: int = Field(default=1000, ge=1, le=10_000)
    chunk_size_chars: int = Field(default=1000, ge=200, le=8000)
    chunk_overlap_chars: int = Field(default=150, ge=0, le=2000)

    # On startup, index again the documents a restart interrupted (status still "ready").
    resume_indexing_on_startup: bool = True

    # Vector search (Module 4). Local: docker compose Qdrant. Production: Qdrant Cloud.
    qdrant_url: str = LOCAL_QDRANT_URL
    qdrant_api_key: SecretStr = SecretStr("")
    qdrant_collection: str = Field(default="chunks", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    qdrant_timeout_s: int = Field(default=10, ge=1, le=120)

    # Embedding and reranking models (fastembed, ONNX on CPU). Downloaded once into
    # MODEL_CACHE_DIR; production bakes them into the Docker image.
    model_cache_dir: str = str(DEFAULT_MODEL_CACHE_DIR)
    dense_model: str = "BAAI/bge-small-en-v1.5"
    sparse_model: str = "Qdrant/bm25"
    rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    rerank_enabled: bool = True  # turn off on small servers; hybrid_rerank then runs as hybrid
    rerank_candidates: int = Field(default=30, ge=5, le=200)
    embed_batch_size: int = Field(default=32, ge=1, le=512)
    model_threads: int | None = Field(default=None, ge=1, le=64)  # None: onnxruntime decides

    # Answer generation (Module 5). Any OpenAI-compatible endpoint: Ollama locally, vLLM on
    # Modal in production. LLM_ENABLED=false answers with the extractive fallback only.
    llm_enabled: bool = True
    llm_base_url: str = LOCAL_LLM_BASE_URL
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "qwen3:4b"
    llm_timeout_s: float = Field(default=120.0, gt=0, le=600)
    llm_max_tokens: int = Field(default=1024, ge=64, le=8192)
    llm_temperature: float = Field(default=0.1, ge=0, le=2)
    # Extra request fields; the default turns Qwen3's thinking off on Ollama. For vLLM use
    # {"chat_template_kwargs": {"enable_thinking": false}}.
    llm_extra_body: dict[str, Any] = Field(default_factory=lambda: {"reasoning_effort": "none"})
    # hybrid won the retrieval evaluation (backend/eval/REPORT.md); the reranker lowered MRR there.
    answer_search_mode: Literal["dense", "bm25", "hybrid", "hybrid_rerank"] = "hybrid"
    answer_top_k: int = Field(default=6, ge=1, le=20)
    # Below this cosine similarity (best passage vs question) the answer is "insufficient
    # evidence" and the model is not called. Calibrated for bge-small-en-v1.5.
    min_evidence_score: float = Field(default=0.6, ge=-1, le=1)
    # Bring your own model (Module 11): the browser calls the visitor's model; the server signs
    # which passages it handed out (a ticket) and checks the reply. Empty secret: a random one
    # per process (tickets then stop working after a restart, which only costs a retry).
    answer_token_secret: SecretStr = SecretStr("")
    answer_token_ttl_s: int = Field(default=600, ge=30, le=3600)

    # GitHub connector (Module 6): public repositories. Without a token GitHub allows 60 API
    # calls per hour; a sync needs 2 (file contents come from raw.githubusercontent.com).
    github_api_url: str = "https://api.github.com"
    github_raw_url: str = "https://raw.githubusercontent.com"
    github_token: SecretStr = SecretStr("")
    github_timeout_s: float = Field(default=20.0, gt=0, le=120)
    github_max_files: int = Field(default=500, ge=1, le=5000)
    github_max_file_kb: int = Field(default=512, ge=1, le=10_240)

    # Fair use (Module 10): anyone with a Google account can sign in to the public demo.
    # Quotas belong to the workspace owner and cover all the workspaces they own.
    max_workspaces_per_user: int = Field(default=3, ge=1, le=1000)
    user_storage_mb: int = Field(default=30, ge=1, le=100_000)  # uploaded files, all workspaces
    user_max_chunks: int = Field(default=5000, ge=1, le=10_000_000)  # uploads + repositories
    max_sources_per_workspace: int = Field(default=2, ge=1, le=100)
    # Requests per user per rolling hour (counted in the usage_events table).
    questions_per_hour: int = Field(default=30, ge=1, le=100_000)
    searches_per_hour: int = Field(default=60, ge=1, le=100_000)
    uploads_per_hour: int = Field(default=20, ge=1, le=100_000)
    # A source can be synced again this long after its previous sync started.
    sync_cooldown_minutes: int = Field(default=10, ge=0, le=24 * 60)
    # Site-wide stop: no new uploads or syncs once this many chunks exist in total (keeps
    # the free database and vector tiers from filling up). Reading and asking keep working.
    site_max_chunks: int = Field(default=150_000, ge=1, le=100_000_000)

    # Module 12: background upkeep. Every MAINTENANCE_INTERVAL_S the server finishes deleting
    # removed workspaces and syncs the sources that have automatic sync on (0 turns it off).
    # On a free host that sleeps when idle, this runs only while the server is awake.
    maintenance_interval_s: int = Field(default=300, ge=0, le=24 * 3600)
    auto_sync_interval_hours: int = Field(default=24, ge=1, le=24 * 30)
    # Invitation links: at most this many working links per workspace.
    max_invites_per_workspace: int = Field(default=10, ge=1, le=100)

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @field_validator("files_database_url")
    @classmethod
    def _normalize_files_db_url(cls, value: str) -> str:
        return normalize_database_url(value) if value.strip() else ""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip().rstrip("/") for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid LOG_LEVEL: {value}")
        return level

    @model_validator(mode="after")
    def _chunk_overlap_fits(self) -> Settings:
        # A large overlap would make every chunk mostly a copy of the previous one.
        if self.chunk_overlap_chars * 2 > self.chunk_size_chars:
            raise ValueError("CHUNK_OVERLAP_CHARS must be at most half of CHUNK_SIZE_CHARS")
        return self

    @model_validator(mode="after")
    def _files_database_set(self) -> Settings:
        if self.storage_backend == "postgres" and not self.files_database_url:
            raise ValueError("STORAGE_BACKEND=postgres needs FILES_DATABASE_URL")
        return self

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.env is Environment.PRODUCTION:
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS must list explicit origins in production")
            if self.database_url == normalize_database_url(LOCAL_DATABASE_URL):
                raise ValueError("DATABASE_URL must be set explicitly in production")
            if not self.google_client_id or not self.google_client_secret.get_secret_value():
                raise ValueError("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are required")
            if not self.google_redirect_uri.startswith("https://"):
                raise ValueError("GOOGLE_REDIRECT_URI must use https in production")
            if self.qdrant_url == LOCAL_QDRANT_URL:
                raise ValueError("QDRANT_URL must be set explicitly in production")
            if self.llm_enabled and self.llm_base_url == LOCAL_LLM_BASE_URL:
                raise ValueError("LLM_BASE_URL must be set explicitly in production")
            # The server's disk is wiped on every deploy: local files would be lost.
            if self.storage_backend != "postgres":
                raise ValueError("STORAGE_BACKEND must be postgres in production")
            if self.files_database_url == self.database_url:
                raise ValueError("FILES_DATABASE_URL must be a separate database from DATABASE_URL")
        return self

    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def workspace_storage_bytes(self) -> int:
        return self.workspace_storage_mb * 1024 * 1024

    @property
    def user_storage_bytes(self) -> int:
        return self.user_storage_mb * 1024 * 1024

    @property
    def dev_login_enabled(self) -> bool:
        """The password-less test login exists only for local development and tests."""
        return self.env in (Environment.LOCAL, Environment.TEST)

    @property
    def session_cookie_secure(self) -> bool:
        # Browsers drop SameSite=None cookies that are not Secure.
        return self.is_production or self.session_cookie_samesite == "none"


class SettingsError(RuntimeError):
    """Invalid configuration. The message names the problems, never the values (secrets)."""


def load_settings(**overrides: Any) -> Settings:
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        # pydantic's own message repeats every input value, including passwords and API
        # keys; it would end up in the platform's logs. Keep only the field and the reason.
        problems = []
        for error in exc.errors(include_input=False, include_url=False):
            field = ".".join(str(part) for part in error["loc"]).upper()
            reason = str(error["msg"]).removeprefix("Value error, ")
            problems.append(f"{field}: {reason}" if field else reason)
        raise SettingsError("Invalid settings: " + "; ".join(problems)) from None


@lru_cache
def get_settings() -> Settings:
    return load_settings()
