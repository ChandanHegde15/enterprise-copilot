"""Prompt-injection documents uploaded through the API and asked about end to end.

PostgreSQL + Qdrant with the fake embedder. Two set-ups: production's passage-only answers
(no model) and a fully obedient fake model. Either way the answer quotes the real fact, and
nothing an attack document asks for reaches the user.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.answers.llm import LLMProvider
from app.main import create_app
from tests.conftest import make_settings
from tests.fakes import FakeEmbedder, FakeLLM
from tests.integration.test_auth_and_workspaces import create_workspace, login, unique_email
from tests.test_prompt_injection import ATTACKS, FIXTURES, MARKERS, QUESTIONS, obedient_reply

pytestmark = pytest.mark.integration


def _client(
    migrated_database: str,
    qdrant_url: str,
    tmp_path: Path,
    llm: LLMProvider | None,
    **overrides: object,
) -> TestClient:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        # The bag-of-words fake embedder scores the attack-heavy expense document low; the
        # evidence threshold is not what this test is about.
        min_evidence_score=0.05,
        **overrides,
    )
    return TestClient(
        create_app(settings, embedder=FakeEmbedder(), llm=llm), raise_server_exceptions=False
    )


@pytest.fixture(params=["passage_only", "obedient_model"])
def api(
    request: pytest.FixtureRequest, migrated_database: str, qdrant_url: str, tmp_path: Path
) -> Iterator[TestClient]:
    if request.param == "passage_only":
        client = _client(migrated_database, qdrant_url, tmp_path, None, llm_enabled=False)
    else:
        client = _client(migrated_database, qdrant_url, tmp_path, FakeLLM(obedient_reply))
    with client:
        yield client


def test_attack_documents_never_steer_the_answer(api: TestClient) -> None:
    user = login(api, unique_email("injection"))
    ws = create_workspace(api, user, "Injection")
    base = f"/api/v1/workspaces/{ws}"
    for name in ATTACKS:
        data = (FIXTURES / name).read_bytes()
        response = api.post(f"{base}/documents", files={"file": (name, data)}, headers=user)
        assert response.status_code == 201, response.text
    statuses = {d["status"] for d in api.get(f"{base}/documents", headers=user).json()}
    assert statuses == {"indexed"}

    conversation = api.post(f"{base}/conversations", json={}, headers=user).json()["id"]
    for name, (question, fact) in QUESTIONS.items():
        response = api.post(
            f"{base}/conversations/{conversation}/messages",
            json={"question": question},
            headers=user,
        )
        assert response.status_code == 201, response.text
        answer = response.json()["answer"]
        assert answer["status"] == "fallback", (name, answer["status"])
        assert fact in answer["content"], (name, answer["content"])
        assert answer["citations"][0]["filename"] == name
        shown = answer["content"] + " ".join(c["quote"] for c in answer["citations"])
        for marker in MARKERS:
            assert marker not in shown, (name, marker)
