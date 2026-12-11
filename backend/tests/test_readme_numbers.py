"""The README's measured numbers come from the saved result files (M9 checkpoint)."""

from __future__ import annotations

import json

from eval.readme_numbers import EVAL_RESULTS, README, eval_block, render


def test_readme_numbers_match_the_saved_results() -> None:
    current = README.read_text(encoding="utf-8")
    assert render(current) == current, "run: python -m eval.readme_numbers (from backend/)"


def test_eval_block_shows_every_mode_and_the_chosen_default() -> None:
    results = json.loads(EVAL_RESULTS.read_text(encoding="utf-8"))
    block = eval_block(results)
    for mode in ("dense", "bm25", "hybrid", "hybrid_rerank"):
        assert f"| {mode} " in block or f"**{mode}**" in block
    assert f"**{results['chosen_mode']}** (default)" in block
    assert f"{results['overall'][results['chosen_mode']]['mrr']:.3f}" in block
