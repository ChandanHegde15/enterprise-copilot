"""Retrieval evaluation: Recall@5, Recall@10 and MRR for the four search modes (requirement R7).

Runs the real pipeline end to end: the GitHub connector syncs the pinned commit from
``questions.json`` into an evaluation workspace, the real fastembed models index it, and every
question is sent to ``/search`` in each mode. Relevance is judged per file: a hit counts if it
comes from a file listed in the question's ``relevant``.

- Recall@k: share of a question's relevant files that appear among the top k passages.
- MRR: 1 / rank of the first passage from a relevant file (0 if none in the top 10).

Hybrid fusion (RRF) can give two passages exactly the same score, and Qdrant orders such ties
arbitrarily, so results vary slightly between runs. The search pass is therefore repeated
(``--runs``, default 3); metrics are means over all runs, with the MRR range per mode.

Decision rule (fixed before the first run): the default answer mode is the mode with the best
MRR, ties broken by Recall@5. A mode that needs the reranker (+~330 MB RAM, more latency) must
beat the best mode without it by at least 0.03 MRR to be chosen.

Needs PostgreSQL and Qdrant (``docker compose up -d``) and network access to GitHub. Run from
``backend/``::

    .venv/Scripts/python -m eval.run_eval [--runs 3]

Vectors go to the Qdrant collection ``chunks_eval``; the workspace "Evaluation: encode/httpx
docs" (user eval@example.com) stays in the development database, so a rerun only re-syncs what
changed (nothing, for a pinned commit). Results: ``eval/results.json`` and a Markdown table on
stdout.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.search.service import SearchMode

EVAL_DIR = Path(__file__).resolve().parent
QUESTIONS = EVAL_DIR / "questions.json"
RESULTS = EVAL_DIR / "results.json"
WORKSPACE_NAME = "Evaluation: encode/httpx docs"
EVAL_EMAIL = "eval@example.com"
TOP_K = 10
MIN_RERANK_GAIN = 0.03


def main() -> int:
    runs = int(sys.argv[sys.argv.index("--runs") + 1]) if "--runs" in sys.argv else 3
    spec = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    settings = Settings(qdrant_collection="chunks_eval", llm_enabled=False, rerank_enabled=True)
    app = create_app(settings)
    with TestClient(app, raise_server_exceptions=True) as api:
        login = api.post("/api/v1/auth/dev-login", json={"email": EVAL_EMAIL, "name": "Eval"})
        login.raise_for_status()
        workspace_id = _workspace(api)
        source = _sync(api, workspace_id, spec)
        print(
            f"synced {source['repository']} @ {source['last_commit_sha'][:7]}: "
            f"{source['file_count']} files; last sync {source['last_sync']['counts']}",
            file=sys.stderr,
        )
        passes = [
            {mode.value: _run_mode(api, workspace_id, spec, mode) for mode in SearchMode}
            for _ in range(runs)
        ]

    summary = _summarise(spec, passes)
    RESULTS.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(_markdown(summary))
    return 0


def _workspace(api: TestClient) -> str:
    for ws in api.get("/api/v1/workspaces").json():
        if ws["name"] == WORKSPACE_NAME:
            return ws["id"]
    response = api.post("/api/v1/workspaces", json={"name": WORKSPACE_NAME})
    response.raise_for_status()
    return response.json()["id"]


def _sync(api: TestClient, workspace_id: str, spec: dict) -> dict:
    base = f"/api/v1/workspaces/{workspace_id}/sources"
    existing = [s for s in api.get(base).json() if s["repository"] == spec["repository"]]
    if not existing:
        response = api.post(
            base,
            json={
                "repository": spec["repository"],
                "ref": spec["ref"],
                "include_globs": spec["include_globs"],
            },
        )
    else:
        source_id = existing[0]["id"]
        api.patch(
            f"{base}/{source_id}",
            json={"ref": spec["ref"], "include_globs": spec["include_globs"]},
        ).raise_for_status()
        response = api.post(f"{base}/{source_id}/sync")
    response.raise_for_status()
    # TestClient runs the background sync before it returns.
    source = api.get(f"{base}/{response.json()['id']}").json()
    if source["status"] != "synced":
        raise SystemExit(f"sync failed: {source['error']}")
    docs = api.get(
        f"/api/v1/workspaces/{workspace_id}/documents", params={"source_id": source["id"]}
    ).json()
    not_indexed = [d["source_path"] for d in docs if d["status"] != "indexed"]
    if not_indexed:
        raise SystemExit(f"not indexed: {not_indexed}")
    return source


def _run_mode(api: TestClient, workspace_id: str, spec: dict, mode: SearchMode) -> list[dict]:
    url = f"/api/v1/workspaces/{workspace_id}/search"
    rows = []
    for q in spec["questions"]:
        started = time.perf_counter()
        response = api.post(url, json={"query": q["question"], "mode": mode, "top_k": TOP_K})
        latency_ms = (time.perf_counter() - started) * 1000
        response.raise_for_status()
        body = response.json()
        if body["mode"] != mode:
            raise SystemExit(f"asked for {mode}, the server used {body['mode']}")
        ranked = [hit["filename"] for hit in body["results"]]
        relevant = set(q["relevant"])
        first = next((i + 1 for i, f in enumerate(ranked) if f in relevant), None)
        rows.append(
            {
                "id": q["id"],
                "question": q["question"],
                "kind": q["kind"],
                "recall@5": len(relevant & set(ranked[:5])) / len(relevant),
                "recall@10": len(relevant & set(ranked[:10])) / len(relevant),
                "rr": 1 / first if first else 0.0,
                "first_relevant_rank": first,
                "top3": ranked[:3],
                "latency_ms": round(latency_ms, 1),
            }
        )
    return rows


def _metrics(rows: list[dict]) -> dict:
    return {
        "recall@5": round(statistics.mean(r["recall@5"] for r in rows), 3),
        "recall@10": round(statistics.mean(r["recall@10"] for r in rows), 3),
        "mrr": round(statistics.mean(r["rr"] for r in rows), 3),
        "missed@10": sum(1 for r in rows if r["first_relevant_rank"] is None),
        "median_latency_ms": round(statistics.median(r["latency_ms"] for r in rows), 1),
    }


def _summarise(spec: dict, passes: list[dict[str, list[dict]]]) -> dict:
    # All runs together: each mean is the mean of the per-run means (equal run sizes).
    results = {mode: [row for p in passes for row in p[mode]] for mode in passes[0]}
    overall = {mode: _metrics(rows) for mode, rows in results.items()}
    for mode in overall:
        per_run = [_metrics(p[mode])["mrr"] for p in passes]
        overall[mode]["mrr_range"] = [min(per_run), max(per_run)]
    by_kind = {
        kind: {
            mode: _metrics([r for r in rows if r["kind"] == kind]) for mode, rows in results.items()
        }
        for kind in ("exact", "paraphrase")
    }

    def key(mode: str) -> tuple[float, float]:
        return (overall[mode]["mrr"], overall[mode]["recall@5"])

    best_plain = max(("dense", "bm25", "hybrid"), key=key)
    rerank_gain = overall["hybrid_rerank"]["mrr"] - overall[best_plain]["mrr"]
    chosen = "hybrid_rerank" if rerank_gain >= MIN_RERANK_GAIN else best_plain
    return {
        "repository": spec["repository"],
        "ref": spec["ref"],
        "questions": len(spec["questions"]),
        "runs": len(passes),
        "overall": overall,
        "by_kind": by_kind,
        "best_without_reranker": best_plain,
        "rerank_gain_mrr": round(rerank_gain, 3),
        "chosen_mode": chosen,
        "per_question": passes[0],  # the first run, for inspection
    }


def _markdown(summary: dict) -> str:
    def table(metrics: dict[str, dict]) -> str:
        lines = [
            "| Mode | Recall@5 | Recall@10 | MRR | MRR range | Missed in top 10 | Median latency |",
            "|---|---|---|---|---|---|---|",
        ]
        for mode, m in metrics.items():
            spread = f"{m['mrr_range'][0]:.3f}–{m['mrr_range'][1]:.3f}" if "mrr_range" in m else "–"
            lines.append(
                f"| {mode} | {m['recall@5']:.3f} | {m['recall@10']:.3f} | {m['mrr']:.3f} "
                f"| {spread} | {m['missed@10'] / summary['runs']:.1f} "
                f"| {m['median_latency_ms']:.0f} ms |"
            )
        return "\n".join(lines)

    parts = [
        f"### All {summary['questions']} questions (mean of {summary['runs']} runs)",
        table(summary["overall"]),
        "### Exact-term questions",
        table(summary["by_kind"]["exact"]),
        "### Paraphrased questions",
        table(summary["by_kind"]["paraphrase"]),
        f"\nBest without reranker: **{summary['best_without_reranker']}**; reranker MRR gain "
        f"over it: {summary['rerank_gain_mrr']:+.3f} (threshold {MIN_RERANK_GAIN}). "
        f"Chosen: **{summary['chosen_mode']}**.",
    ]
    return "\n\n".join(parts)


if __name__ == "__main__":
    raise SystemExit(main())
