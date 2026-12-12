"""Answer-quality regression gate (Module 10, part 2): the no-model answer evaluation on the demo
documents, with the real search models, must not fall below the saved baseline.

The baseline is ``eval/answer_baseline.json``, written by
``python -m eval.answer_eval --model none --save-baseline``. An intentional change that makes
answers better raises it; one that makes them worse fails here with the questions it broke.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.search.embeddings import FastEmbedder
from eval.answer_eval import BASELINE, evaluate, load_spec, regressions, seed_workspace, summarise
from tests.conftest import make_settings
from tests.integration.test_auth_and_workspaces import login, unique_email

pytestmark = pytest.mark.integration


def test_no_model_answers_do_not_regress(
    migrated_database: str, qdrant_url: str, tmp_path: Path
) -> None:
    settings = make_settings(
        database_url=migrated_database,
        qdrant_url=qdrant_url,
        storage_dir=str(tmp_path / "uploads"),
        llm_enabled=False,
        questions_per_hour=1000,
    )
    with TestClient(create_app(settings, embedder=FastEmbedder(settings))) as api:
        headers = login(api, unique_email("answer-eval"))
        api.headers.update(headers)
        ws = seed_workspace(api, "Answer quality gate")
        rows = evaluate(api, ws, load_spec())

    summary = summarise(rows)
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    misses = [f"{r['id']} ({r['status']}): {r['answer'][:120]}" for r in rows if not r["correct"]]
    assert not regressions(summary, baseline), (regressions(summary, baseline), misses)
    assert summary["questions"] == baseline["questions"]
