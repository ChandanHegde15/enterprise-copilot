"""Fair-use helpers (Module 10) that need no database; the limits themselves are tested in
``tests/integration/test_limits.py``."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import limits
from app.core.errors import TooManyRequestsError, register_error_handlers
from app.models import UsageKind
from tests.conftest import make_settings


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "1 min"), (1, "1 min"), (60, "1 min"), (61, "2 min"), (3599.5, "60 min")],
)
def test_wait_text_rounds_up_and_is_never_zero(seconds: float, text: str) -> None:
    assert limits.wait_text(seconds) == text


def test_sync_wait() -> None:
    settings = make_settings(sync_cooldown_minutes=10)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    assert limits.sync_wait_s(settings, None, now) == 0
    assert limits.sync_wait_s(settings, now - timedelta(minutes=4), now) == 360
    assert limits.sync_wait_s(settings, now - timedelta(minutes=10), now) == 0
    assert limits.sync_wait_s(make_settings(sync_cooldown_minutes=0), now, now) == 0


def test_rate_limits_come_from_settings() -> None:
    settings = make_settings(questions_per_hour=1, searches_per_hour=2, uploads_per_hour=3)
    assert [limits.rate_limit(settings, k) for k in UsageKind] == [1, 2, 3]


def test_default_limits_match_the_plan() -> None:
    settings = make_settings()
    assert settings.max_workspaces_per_user == 3
    assert settings.user_storage_bytes == 30 * 1024 * 1024
    assert settings.user_max_chunks == 5000
    assert settings.max_sources_per_workspace == 2
    assert (settings.questions_per_hour, settings.searches_per_hour) == (30, 60)
    assert settings.uploads_per_hour == 20
    assert settings.sync_cooldown_minutes == 10
    assert settings.site_max_chunks == 150_000


def test_lock_keys_differ_per_user_and_kind() -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    keys = {limits._lock_key(u, k) for u in (a, b) for k in UsageKind}
    assert len(keys) == 6
    assert all(-(2**63) <= key < 2**63 for key in keys)


def test_429_is_problem_json_with_retry_after() -> None:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/limited")
    async def limited() -> None:
        raise TooManyRequestsError("Slow down.", retry_after_s=90.4, extra={"limit": "search"})

    response = TestClient(app).get("/limited")
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "90"
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["detail"] == "Slow down."
    assert body["retry_after_s"] == 90
    assert body["limit"] == "search"


def test_counts_are_pluralised() -> None:
    assert limits.count_of(1, "question") == "1 question"
    assert limits.count_of(30, "question") == "30 questions"
    assert limits.count_of(60, "search") == "60 searches"
    assert limits.count_of(2, "repository source") == "2 repository sources"
