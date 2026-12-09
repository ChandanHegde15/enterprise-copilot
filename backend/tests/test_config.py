import pytest
from pydantic import ValidationError

from app.core.config import Environment, Settings, normalize_database_url
from tests.conftest import make_production_settings, make_settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "postgresql+asyncpg://u:p@localhost:5432/db",
            "postgresql+asyncpg://u:p@localhost:5432/db",
        ),
        ("postgres://u:p@host/db", "postgresql+asyncpg://u:p@host/db"),
        # Neon-style URL: libpq options converted/removed for asyncpg
        (
            "postgresql://u:p@ep-x.neon.tech/db?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://u:p@ep-x.neon.tech/db?ssl=require",
        ),
        ("postgresql://u:p@host/db?sslmode=disable", "postgresql+asyncpg://u:p@host/db"),
        (
            "postgresql://u:p@host/db?application_name=copilot",
            "postgresql+asyncpg://u:p@host/db?application_name=copilot",
        ),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_normalize_database_url_rejects_other_databases() -> None:
    with pytest.raises(ValueError, match="PostgreSQL"):
        normalize_database_url("mysql://u:p@host/db")


def test_cors_origins_parsed_from_comma_separated_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, https://copilot.vercel.app/ ,")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.cors_origins == ["http://localhost:3000", "https://copilot.vercel.app"]


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError, match="explicit origins"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            env=Environment.PRODUCTION,
            database_url="postgresql://u:p@prod-host/db",
            cors_origins=["*"],
        )


def test_production_requires_explicit_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    # CI sets DATABASE_URL for the test database; this test needs the built-in default.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(_env_file=None, env=Environment.PRODUCTION)  # type: ignore[call-arg]


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ValidationError, match="LOG_LEVEL"):
        Settings(_env_file=None, log_level="loud")  # type: ignore[call-arg]


def test_production_requires_google_credentials() -> None:
    with pytest.raises(ValidationError, match="GOOGLE_CLIENT_ID"):
        make_production_settings(google_client_secret="")


def test_production_requires_https_redirect_uri() -> None:
    with pytest.raises(ValidationError, match="https"):
        make_production_settings(google_redirect_uri="http://api.example.com/callback")


def test_session_cookie_secure_and_dev_login_by_environment() -> None:
    production = make_production_settings()
    assert production.session_cookie_secure is True
    assert production.dev_login_enabled is False

    local = make_settings(env=Environment.LOCAL)
    assert local.session_cookie_secure is False
    assert local.dev_login_enabled is True
    assert make_settings(session_cookie_samesite="none").session_cookie_secure is True


def test_google_secret_is_not_shown_in_repr() -> None:
    settings = make_production_settings()
    assert "test-client-secret" not in repr(settings)


def test_production_requires_database_file_storage() -> None:
    with pytest.raises(ValidationError, match="STORAGE_BACKEND must be postgres"):
        make_production_settings(storage_backend="local")


def test_postgres_storage_needs_files_database_url() -> None:
    with pytest.raises(ValidationError, match="needs FILES_DATABASE_URL"):
        make_settings(storage_backend="postgres", files_database_url="")


def test_files_database_must_differ_from_the_app_database() -> None:
    url = "postgresql://u:p@ep-x.neon.tech/db?sslmode=require"
    with pytest.raises(ValidationError, match="separate database"):
        make_production_settings(database_url=url, files_database_url=url)


def test_files_database_url_is_converted_for_asyncpg() -> None:
    settings = make_production_settings(
        files_database_url="postgresql://u:p@ep-y.neon.tech/files?sslmode=require"
    )
    assert (
        settings.files_database_url == "postgresql+asyncpg://u:p@ep-y.neon.tech/files?ssl=require"
    )
    assert settings.workspace_storage_bytes == 50 * 1024 * 1024


def test_invalid_settings_error_never_shows_values(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import SettingsError, load_settings

    monkeypatch.setenv("ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:db-password-123@db.example.com/app")
    monkeypatch.setenv("QDRANT_API_KEY", "qdrant-key-456")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "google-secret-789")
    with pytest.raises(SettingsError) as caught:
        load_settings(_env_file=None)
    message = str(caught.value)
    assert "GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are required" in message
    for secret in ("db-password-123", "qdrant-key-456", "google-secret-789"):
        assert secret not in message
    assert caught.value.__cause__ is None and caught.value.__suppress_context__
