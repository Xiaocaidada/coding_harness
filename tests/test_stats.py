import json
from pathlib import Path

import pytest

from coding_harness.eval.stats import (
    load_results,
    mcnemar_exact,
    paired_bootstrap_ci,
    paired_summary,
)


def test_mcnemar_no_discordant() -> None:
    result = mcnemar_exact([(True, True), (False, False)])

    assert result.b == 0
    assert result.c == 0
    assert result.p_value == 1.0


def test_mcnemar_five_one_sided_discordant() -> None:
    result = mcnemar_exact([(False, True)] * 5)

    assert result.b == 0
    assert result.c == 5
    assert result.p_value == 0.0625


def test_mcnemar_known_uneven_vector() -> None:
    pairs = [(True, False)] + [(False, True)] * 9

    result = mcnemar_exact(pairs)

    assert result.b == 1
    assert result.c == 9
    assert result.p_value == pytest.approx(22 / 1024)


def test_mcnemar_symmetric_discordant_is_not_significant() -> None:
    result = mcnemar_exact(
        [(True, False), (True, False), (True, False)]
        + [(False, True), (False, True), (False, True)]
    )

    assert result.b == 3
    assert result.c == 3
    assert result.p_value == 1.0


def test_bootstrap_is_deterministic_with_seed() -> None:
    pairs = [(True, False), (False, True), (True, True), (False, False)]

    first = paired_bootstrap_ci(pairs, iterations=500, seed=7)
    second = paired_bootstrap_ci(pairs, iterations=500, seed=7)

    assert first == second
    assert first.low <= first.delta <= first.high


def test_bootstrap_full_improvement() -> None:
    result = paired_bootstrap_ci([(False, True)] * 6, iterations=500, seed=1)

    assert result.delta == 1.0
    assert result.low == 1.0
    assert result.high == 1.0


def test_bootstrap_empty() -> None:
    result = paired_bootstrap_ci([], iterations=10)

    assert result.delta == 0.0
    assert result.low == 0.0
    assert result.high == 0.0


def test_paired_summary_pairs_by_task_and_repeat() -> None:
    rows_a = [
        {"task_id": "t1", "repeat": 1, "resolved": True},
        {"task_id": "t1", "repeat": 2, "resolved": False},
        {"task_id": "t2", "repeat": 1, "resolved": False},
        {"task_id": "t2", "repeat": 2, "resolved": False},
    ]
    rows_b = [
        {"task_id": "t2", "repeat": 2, "resolved": True},
        {"task_id": "t1", "repeat": 1, "resolved": False},
        {"task_id": "t1", "repeat": 2, "resolved": True},
        {"task_id": "t2", "repeat": 1, "resolved": False},
    ]

    summary = paired_summary(rows_a, rows_b, iterations=200, seed=3)

    assert summary["n"] == 4
    assert summary["a"] == {"resolved": 1, "rate": 0.25}
    assert summary["b"] == {"resolved": 2, "rate": 0.5}
    assert summary["delta"] == 0.25
    assert summary["discordant"] == {
        "a_only": 1,
        "b_only": 2,
        "both": 0,
        "neither": 1,
    }
    assert summary["mcnemar"]["b"] == 1
    assert summary["mcnemar"]["c"] == 2
    assert summary["mcnemar"]["p_value"] == 1.0


def test_paired_summary_rejects_mismatched_keys() -> None:
    with pytest.raises(ValueError):
        paired_summary(
            [{"task_id": "t1", "repeat": 1, "resolved": True}],
            [{"task_id": "t2", "repeat": 1, "resolved": True}],
        )


def test_paired_summary_rejects_duplicate_rows() -> None:
    row = {"task_id": "t1", "repeat": 1, "resolved": True}
    with pytest.raises(ValueError):
        paired_summary([row, row], [row])


def test_load_results(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    rows = [
        {"task_id": "t1", "repeat": 1, "resolved": True},
        {"task_id": "t1", "repeat": 2, "resolved": False},
    ]
    path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n",
        encoding="utf-8",
    )

    assert load_results(path) == rows