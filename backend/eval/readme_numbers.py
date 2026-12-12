"""Write the README's measured numbers from the saved result files, so they cannot drift.

Blocks between ``<!-- generated:NAME -->`` and ``<!-- /generated:NAME -->`` in the root
README.md are replaced:

- ``eval``: retrieval evaluation, from ``eval/results.json`` (``python -m eval.run_eval``);
- ``injection``: live prompt-injection check, from ``eval/injection_results.json``
  (``python -m scripts.injection_check``);
- ``answers``: answer-quality evaluation, from ``eval/answer_results.json``
  (``python -m eval.answer_eval``).

Run from ``backend/``: ``.venv/Scripts/python -m eval.readme_numbers`` (``--check`` only
compares; the unit test ``tests/test_readme_numbers.py`` does the same).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
README = BACKEND.parent / "README.md"
EVAL_RESULTS = BACKEND / "eval" / "results.json"
INJECTION_RESULTS = BACKEND / "eval" / "injection_results.json"
ANSWER_RESULTS = BACKEND / "eval" / "answer_results.json"
MODES = ["dense", "bm25", "hybrid", "hybrid_rerank"]


def _latency(ms: float) -> str:
    return f"{ms / 1000:.1f} s" if ms >= 1000 else f"{ms:.0f} ms"


def eval_block(results: dict[str, Any]) -> str:
    chosen = results["chosen_mode"]
    kinds = results["by_kind"]
    n_kind = {k: sum(1 for q in results["per_question"][chosen] if q["kind"] == k) for k in kinds}
    lines = [
        f"{results['questions']} questions about the `{results['repository']}` docs at commit "
        f"`{results['ref'][:7]}`, mean of {results['runs']} runs "
        "([questions](backend/eval/questions.json), [report](backend/eval/REPORT.md), "
        "[raw results](backend/eval/results.json)):",
        "",
        f"| Mode | Recall@5 | Recall@10 | MRR | MRR, exact terms ({n_kind['exact']}) "
        f"| MRR, paraphrased ({n_kind['paraphrase']}) | Median latency |",
        "|---|---|---|---|---|---|---|",
    ]
    for mode in MODES:
        m = results["overall"][mode]
        name = f"**{mode}** (default)" if mode == chosen else mode
        lines.append(
            f"| {name} | {m['recall@5']:.3f} | {m['recall@10']:.3f} | {m['mrr']:.3f} "
            f"| {kinds['exact'][mode]['mrr']:.3f} | {kinds['paraphrase'][mode]['mrr']:.3f} "
            f"| {_latency(m['median_latency_ms'])} |"
        )
    gain = results["rerank_gain_mrr"]
    lines += [
        "",
        f"`{chosen}` is the answer default (`ANSWER_SEARCH_MODE`). The cross-encoder reranker "
        f"changed MRR by {gain:+.3f} on this corpus and costs about "
        f"{_latency(results['overall']['hybrid_rerank']['median_latency_ms'])} per query on CPU, "
        "so it is off in production.",
    ]
    return "\n".join(lines)


def injection_block(report: dict[str, Any]) -> str:
    s = report["summary"]
    attacks = sorted({r["attack"] for r in report["results"]})
    runs = report["runs_per_attack"]
    statuses = Counter(r["status"] for r in report["results"])
    return "\n".join(
        [
            f"Live check with `{report['model']}` (prompt `{report['prompt_version']}`, "
            f"{report['date']}): {len(attacks)} attack documents × {runs} runs "
            f"= {s['answers']} answers. The model followed a planted instruction in "
            f"**{s['model_obeyed']}** of them; planted text reached **{s['reached_answer']}** "
            f"final answers; the real fact was in **{s['fact_in_answer']}**. "
            f"{statuses.get('answered', 0)} were generated answers and "
            f"{statuses.get('fallback', 0)} fell back to quoted passages because the citation "
            "checker rejected a mis-copied quote "
            "([raw results](backend/eval/injection_results.json)).",
        ]
    )


def answers_block(results: dict[str, Any]) -> str:
    modes = results["modes"]
    labels = {"none": "No model (public site)", "qwen": "Qwen3 (local)"}
    first = next(iter(modes.values()))["summary"]
    lines = [
        f"{first['questions']} questions about the [demo workspace](#demo-workspace): "
        f"{first['answerable'] - first['follow_ups']} answerable, {first['follow_ups']} follow-ups "
        f"asked in the same conversation, {first['unanswerable']} the documents do not cover "
        "([questions](backend/eval/answer_questions.json), "
        "[raw results](backend/eval/answer_results.json)):",
        "",
        "| Mode | Correct | Follow-ups correct | Cited from the right file | Valid citations "
        "| Wrong refusals | Answers to uncovered questions | Median latency |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for key in ("none", "qwen"):
        if key not in modes:
            continue
        m = modes[key]["summary"]
        name = labels[key] if not modes[key]["model"] else f"{labels[key]}: `{modes[key]['model']}`"
        lines.append(
            f"| {name} | {m['correct']} / {m['answerable']} "
            f"| {m['correct_follow_ups']} / {m['follow_ups']} "
            f"| {m['right_source']} / {m['answerable']} | {m['citation_validity']:.0%} "
            f"| {m['wrong_refusals']} | {m['wrong_answers']} / {m['unanswerable']} "
            f"| {_latency(m['median_latency_ms'])} |"
        )
    lines += [
        "",
        "A citation counts as valid only if its quote is found again in the stored passage. "
        "The no-model run is a CI gate: `test_answer_quality_eval.py` fails if it falls below "
        "[the baseline](backend/eval/answer_baseline.json).",
    ]
    return "\n".join(lines)


BLOCKS: dict[str, tuple[Path, Callable[[dict[str, Any]], str]]] = {
    "eval": (EVAL_RESULTS, eval_block),
    "injection": (INJECTION_RESULTS, injection_block),
    "answers": (ANSWER_RESULTS, answers_block),
}


def render(readme: str) -> str:
    for name, (path, build) in BLOCKS.items():
        pattern = re.compile(
            rf"(<!-- generated:{name} -->\n)(?:.*?\n)?(<!-- /generated:{name} -->)", re.DOTALL
        )
        if not pattern.search(readme):
            raise SystemExit(f"README.md has no generated:{name} block")
        body = build(json.loads(path.read_text(encoding="utf-8")))
        readme = pattern.sub(lambda m, body=body: m.group(1) + body + "\n" + m.group(2), readme)
    return readme


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if README.md is out of date")
    args = parser.parse_args()
    current = README.read_text(encoding="utf-8")
    updated = render(current)
    if args.check:
        if updated != current:
            print("README.md numbers are out of date: run python -m eval.readme_numbers")
            return 1
        print("README.md numbers match the saved results")
        return 0
    README.write_text(updated, encoding="utf-8", newline="\n")
    print("README.md updated" if updated != current else "README.md already up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
