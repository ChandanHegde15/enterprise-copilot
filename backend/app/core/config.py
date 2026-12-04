"""Application settings, loaded from environment variables (and a local .env file)."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

LOCAL_DATABASE_URL = "postgresql+asyncpg://copilot:copilot@127.0.0.1:5432/copilot"
# Must match the redirect URI registered for the Google OAuth client exactly.
LOCAL_GOOGLE_REDIRECT_URI = "http://127.0.0.1:8000/api/v1/auth/google/callback"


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

    # Document ingestion. Original files go to a local folder in development (git-ignored);
    # production switches to S3-compatible storage (Cloudflare R2) in Module 8.
    storage_dir: str = "data/uploads"
    max_upload_mb: int = Field(default=20, ge=1, le=200)
    max_pdf_pages: int = Field(default=1000, ge=1, le=10_000)
    chunk_size_chars: int = Field(default=1000, ge=200, le=8000)
    chunk_overlap_chars: int = Field(default=150, ge=0, le=2000)

    @field_validator("database_url")
    @classmethod
    def _normalize_db_url(cls, value: str) -> str:
        return normalize_database_url(value)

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
        return self

    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def dev_login_enabled(self) -> bool:
        """The password-less test login exists only for local development and tests."""
        return self.env in (Environment.LOCAL, Environment.TEST)

    @property
    def session_cookie_secure(self) -> bool:
        # Browsers drop SameSite=None cookies that are not Secure.
        return self.is_production or self.session_cookie_samesite == "none"


@lru_cache
def get_settings() -> Settings:
    return Settings()
