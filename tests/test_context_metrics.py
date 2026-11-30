from pathlib import Path

from coding_harness.eval.report import write_report
from coding_harness.runtime.metrics import (
    cache_hit_ratio,
    retrieval_hit_rate,
    token_drift,
    truncation_rate,
)


def test_metric_formulas() -> None:
    assert token_drift(120, 100) == 0.2
    assert cache_hit_ratio(40, 50) == 0.8
    assert truncation_rate(1, 4) == 0.25
    assert retrieval_hit_rate(2, 4) == 0.5


def test_cache_hit_ratio_is_capped_at_one() -> None:
    assert cache_hit_ratio(60, 50) == 1.0


def test_metrics_return_none_when_denominator_is_zero() -> None:
    assert token_drift(10, 0) is None
    assert cache_hit_ratio(10, 0) is None
    assert truncation_rate(1, 0) is None
    assert retrieval_hit_rate(1, 0) is None


def test_report_contains_context_metrics(tmp_path: Path) -> None:
    result = {
        "run_id": "run_test",
        "task_id": "task-1",
        "task_version": 1,
        "category": "bugfix-localized",
        "repeat": 1,
        "model": "fake",
        "outcome": "resolved",
        "resolved": True,
        "f2p": {"passed": 1, "total": 1},
        "p2p": {"passed": 1, "total": 1},
        "steps": 2,
        "tokens_in": 80,
        "tokens_out": 20,
        "estimated_input": 100,
        "actual_input": 80,
        "cached_tokens": 40,
        "expected_hit_tokens": 50,
        "cached_tokens_reported": True,
        "truncated_results": 1,
        "tool_results": 4,
        "retrieved_files": 4,
        "retrieval_hits": 2,
        "compactions": 3,
        "detail": "ok",
    }
    config = {
        "run_id": "run_test",
        "agent": "baseline",
        "model": "fake",
        "harness_commit": "abc",
        "task_set_version": "v1",
        "repeats": 1,
        "started_at": "2026-11-30T00:00:00Z",
    }
    path = tmp_path / "report.md"

    write_report([result], config, path)
    text = path.read_text(encoding="utf-8")

    assert "## 6. Context metrics" in text
    assert "25.0%" in text  # token drift (100 vs 80)
    assert "80.0%" in text  # cache hit (40 / 50)
    assert "50.0%" in text  # truncation and retrieval hit
    assert "| compactions | 3 |" in text