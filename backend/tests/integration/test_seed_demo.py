"""The demo workspace seed script, run against the test app (fake embedder, no model)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from scripts.seed_demo import WORKSPACE, demo_files, seed
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder
from tests.integration.test_auth_and_workspaces import login, unique_email

pytestmark = pytest.mark.integration


@pytest.fixture
def api(migrated_database: str, qdrant_url: str, tmp_path: Path) -> Iterator[TestClient]:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        llm_enabled=False,
        min_evidence_score=-1.0,  # the fake embedder's scores are not calibrated
    )
    with TestClient(create_app(settings, embedder=FakeEmbedder())) as client:
        yield client


def test_seed_creates_an_indexed_demo_workspace_and_can_run_again(api: TestClient) -> None:
    user = login(api, unique_email("demo"))
    logs: list[str] = []

    ws = seed(api, user, sleep=lambda _s: None, log=logs.append)
    again = seed(api, user, sleep=lambda _s: None, log=logs.append)

    assert again == ws
    workspaces = api.get("/api/v1/workspaces", headers=user).json()
    assert [w["name"] for w in workspaces] == [WORKSPACE]
    documents = api.get(f"/api/v1/workspaces/{ws}/documents", headers=user).json()
    assert sorted(d["filename"] for d in documents) == sorted(f[0] for f in demo_files())
    assert {d["status"] for d in documents} == {"indexed"}
    assert sum("skip" in line for line in logs) == len(documents)  # the second run skipped all

    # The generated PDF keeps its pages, so citations can point at them.
    pdf = next(d for d in documents if d["filename"] == "it-security-policy.pdf")
    chunks = api.get(f"/api/v1/workspaces/{ws}/documents/{pdf['id']}/chunks", headers=user).json()
    assert {c["page"] for c in chunks} == {1, 2, 3}

    conversation = api.post(f"/api/v1/workspaces/{ws}/conversations", json={}, headers=user)
    answer = api.post(
        f"/api/v1/workspaces/{ws}/conversations/{conversation.json()['id']}/messages",
        json={"question": "What does error code SEC-401 mean?"},
        headers=user,
    ).json()["answer"]
    assert answer["status"] == "fallback"
    assert "SEC-401" in answer["content"]
    assert answer["citations"][0]["filename"] == "it-security-policy.pdf"
    assert answer["citations"][0]["page"] == 2
