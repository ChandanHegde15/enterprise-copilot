"""The production smoke script, run against the test app (model off → fallback answer)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from scripts.smoke import SmokeFailure, run
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder
from tests.integration.test_auth_and_workspaces import login, unique_email

pytestmark = pytest.mark.integration

ORIGIN = "http://testserver"


@pytest.fixture
def api(migrated_database: str, qdrant_url: str, tmp_path) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        cors_origins=[ORIGIN],
        llm_enabled=False,
        min_evidence_score=-1.0,  # the fake embedder's scores are not calibrated
    )
    with TestClient(create_app(settings, embedder=FakeEmbedder())) as client:
        yield client


def session_of(headers: dict[str, str]) -> str:
    return headers["Cookie"].split("=", 1)[1]


def test_smoke_passes_with_the_fallback_and_checks_isolation(api: TestClient) -> None:
    first = session_of(login(api, unique_email("smoke")))
    second = session_of(login(api, unique_email("smoke2")))
    report = run(
        api,
        origin=ORIGIN,
        session=first,
        second_session=second,
        expect="fallback",
        production=False,
        fact=None,  # the fake embedder ranks sentences arbitrarily
        sleep=lambda _s: None,
    )
    assert "a second account gets 404 on this workspace" in report.steps
    assert any(step.startswith("answer status fallback") for step in report.steps)


def test_smoke_fails_when_the_expected_status_differs(api: TestClient) -> None:
    session = session_of(login(api, unique_email("smoke")))
    with pytest.raises(SmokeFailure, match="expected answered"):
        run(api, origin=ORIGIN, session=session, production=False, sleep=lambda _s: None)
