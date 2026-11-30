"""Aggregate results into a fixed-format Markdown report."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from coding_harness.eval.flaky import analyze_tasks, infra_error_rate
from coding_harness.runtime.metrics import (
    cache_hit_ratio,
    retrieval_hit_rate,
    token_drift,
    truncation_rate,
)


def _rate(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "n/a"
    return f"{numerator / denominator:.1%}"


def _markdown_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |"]
    lines.append("|" + "|".join("---" for _ in headers) + "|")
    for row in rows:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def write_report(results: list[dict], config: dict, path: Path) -> None:
    total = len(results)
    infra = sum(1 for result in results if result["outcome"] == "infra_error")
    graded = total - infra
    resolved = sum(1 for result in results if result["resolved"])

    lines = [
        f"# Eval report — {config['run_id']}",
        "",
        f"- agent: `{config['agent']}`",
        f"- model: `{config['model']}`",
        f"- harness commit: `{config['harness_commit']}`",
        f"- task set version: `{config['task_set_version']}`",
        f"- repeats: {config['repeats']}",
        f"- started: {config['started_at']}",
        "",
        "## 1. Summary",
        "",
        f"- runs: {total}",
        f"- graded runs (excluding infra_error): {graded}",
        f"- resolved: {resolved}",
        f"- resolved rate (graded): {_rate(resolved, graded)}",
        f"- infra_error: {infra}",
        f"- infra_error rate: {_rate(infra, total)}",
        "",
    ]

    if infra > 0.05 * max(total, 1):
        lines += ["> WARNING: infra_error exceeds 5%; this run is invalid.", ""]

    dev_results = [result for result in results if not result.get("holdout", False)]
    holdout_results = [result for result in results if result.get("holdout", False)]
    lines += ["### Split summary", ""]
    lines += _markdown_table(
        ["split", "runs", "resolved", "rate"],
        [
            [
                "dev",
                str(len(dev_results)),
                str(sum(1 for result in dev_results if result["resolved"])),
                _rate(
                    sum(1 for result in dev_results if result["resolved"]),
                    len(dev_results),
                ),
            ],
            [
                "holdout",
                str(len(holdout_results)),
                str(sum(1 for result in holdout_results if result["resolved"])),
                _rate(
                    sum(1 for result in holdout_results if result["resolved"]),
                    len(holdout_results),
                ),
            ],
        ],
    )
    lines.append("")

    flaky_rows = analyze_tasks(results)
    if any(row.repeats > 1 for row in flaky_rows):
        lines += ["### Flaky tasks", ""]
        lines += _markdown_table(
            ["task", "repeats", "resolved", "outcomes", "flaky"],
            [
                [
                    row.task_id,
                    str(row.repeats),
                    str(row.resolved),
                    ", ".join(row.outcomes),
                    "yes" if row.flaky else "no",
                ]
                for row in flaky_rows
            ],
        )
    else:
        lines += ["### Flaky tasks", "", "n/a (repeats=1)"]
    lines.append("")

    outcomes = Counter(result["outcome"] for result in results)
    lines += ["## 2. Outcomes", ""]
    lines += _markdown_table(
        ["outcome", "count"],
        [[outcome, str(count)] for outcome, count in sorted(outcomes.items())],
    )
    lines.append("")

    by_category: dict[str, list[dict]] = defaultdict(list)
    for result in results:
        by_category[result.get("category", "unknown")].append(result)
    rows = []
    for category, items in sorted(by_category.items()):
        category_infra = sum(1 for item in items if item["outcome"] == "infra_error")
        category_graded = len(items) - category_infra
        category_resolved = sum(1 for item in items if item["resolved"])
        rows.append(
            [
                category,
                str(len(items)),
                str(category_resolved),
                _rate(category_resolved, category_graded),
            ]
        )
    lines += ["## 3. By category", ""]
    lines += _markdown_table(["category", "runs", "resolved", "rate"], rows)
    lines.append("")

    lines += ["## 4. By task", ""]
    task_rows = []
    for result in results:
        task_rows.append(
            [
                result["task_id"],
                f"v{result['task_version']}",
                str(result["repeat"]),
                result["outcome"],
                "yes" if result["resolved"] else "no",
                f"{result['f2p']['passed']}/{result['f2p']['total']}",
                f"{result['p2p']['passed']}/{result['p2p']['total']}",
                str(result.get("steps", 0)),
                str(result.get("tokens_in", 0)),
                str(result.get("tokens_out", 0)),
                result.get("detail", ""),
            ]
        )
    lines += _markdown_table(
        [
            "task",
            "version",
            "repeat",
            "outcome",
            "resolved",
            "f2p",
            "p2p",
            "steps",
            "tokens_in",
            "tokens_out",
            "detail",
        ],
        task_rows,
    )
    lines.append("")

    failures = [result for result in results if not result["resolved"]]
    lines += ["## 5. Failures", ""]
    if failures:
        lines += _markdown_table(
            ["task", "repeat", "outcome", "detail"],
            [
                [
                    result["task_id"],
                    str(result["repeat"]),
                    result["outcome"],
                    result.get("detail", ""),
                ]
                for result in failures
            ],
        )
    else:
        lines.append("None.")
    lines.append("")

    if holdout_results:
        lines += ["### Holdout results", ""]
        lines += _markdown_table(
            ["task", "repeat", "outcome", "resolved"],
            [
                [
                    result["task_id"],
                    str(result["repeat"]),
                    result["outcome"],
                    "yes" if result["resolved"] else "no",
                ]
                for result in holdout_results
            ],
        )
        lines.append("")

    estimated_input = sum(result.get("estimated_input", 0) for result in results)
    actual_input = sum(result.get("actual_input", 0) for result in results)
    reported_cache = [
        result for result in results if result.get("cached_tokens_reported")
    ]
    cached_tokens = sum(result.get("cached_tokens", 0) for result in reported_cache)
    expected_hit_tokens = sum(
        result.get("expected_hit_tokens", 0) for result in reported_cache
    )
    truncated_results = sum(result.get("truncated_results", 0) for result in results)
    tool_results = sum(result.get("tool_results", 0) for result in results)
    retrieved_files = sum(result.get("retrieved_files", 0) for result in results)
    retrieval_hits = sum(result.get("retrieval_hits", 0) for result in results)
    compactions = sum(result.get("compactions", 0) for result in results)

    def _fmt(value: float | None, *, percent: bool = False) -> str:
        if value is None:
            return "n/a"
        return f"{value:.1%}" if percent else f"{value:.3f}"

    context_rows = [
        ["estimated / actual input", f"{estimated_input} / {actual_input}"],
        ["token drift", _fmt(token_drift(estimated_input, actual_input), percent=True)],
        [
            "cache hit ratio",
            _fmt(
                cache_hit_ratio(cached_tokens, expected_hit_tokens)
                if reported_cache
                else None,
                percent=True,
            ),
        ],
        [
            "truncation rate",
            _fmt(truncation_rate(truncated_results, tool_results), percent=True),
        ],
        [
            "retrieval hit rate",
            _fmt(retrieval_hit_rate(retrieval_hits, retrieved_files), percent=True),
        ],
        ["compactions", str(compactions)],
    ]
    lines += ["## 6. Context metrics", ""]
    lines += _markdown_table(["metric", "value"], context_rows)
    lines.append("")

    planner_rows = [
        result
        for result in results
        if result.get("planner_status") not in {None, "disabled"}
    ]
    if planner_rows:
        planner_valid = sum(
            1 for result in planner_rows if result.get("planner_valid")
        )
        planner_fallback = sum(
            1 for result in planner_rows if result.get("planner_fallback")
        )
        planner_tokens_in = sum(
            result.get("planner_tokens_in", 0) for result in planner_rows
        )
        planner_tokens_out = sum(
            result.get("planner_tokens_out", 0) for result in planner_rows
        )
        planner_cost = sum(
            result.get("planner_cost_usd", 0.0) for result in planner_rows
        )
        planner_wall = sum(
            result.get("planner_wall_ms", 0) for result in planner_rows
        )
        lines += ["### Planner", ""]
        lines += _markdown_table(
            ["metric", "value"],
            [
                ["runs", str(len(planner_rows))],
                ["valid rate", _rate(planner_valid, len(planner_rows))],
                ["fallback rate", _rate(planner_fallback, len(planner_rows))],
                ["tokens in / out", f"{planner_tokens_in} / {planner_tokens_out}"],
                ["cost usd", f"{planner_cost:.4f}"],
                ["wall ms", str(planner_wall)],
            ],
        )
        lines.append("")

    if config.get("agent") == "baseline":
        notes = [
            "- baseline runs use a real model; token counts come from provider usage.",
            "- cost uses runtime/pricing.py; unknown models report 0.0 with pricing_version=unpriced.",
            "- traces: traces/<task>/r<repeat>/events.jsonl.",
        ]
    else:
        notes = [
            "- deterministic fake agents; token/cost metrics are zero.",
            "- synthetic traces are written for every fake-agent run.",
        ]
    lines += ["## 7. Notes", "", *notes, ""]

    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")