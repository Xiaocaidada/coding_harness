import json
from pathlib import Path

from coding_harness.eval.flaky import (
    analyze_tasks,
    infra_error_rate,
    write_flaky_json,
)
from coding_harness.eval.report import write_report


def _row(task_id: str, repeat: int, resolved: bool, outcome: str = "resolved") -> dict:
    return {
        "run_id": "run_test",
        "task_id": task_id,
        "task_version": 1,
        "category": "bugfix-localized",
        "repeat": repeat,
        "outcome": outcome
        if resolved or outcome != "resolved"
        else "failed_tests",
        "resolved": resolved,
        "f2p": {"passed": 1 if resolved else 0, "total": 1},
        "p2p": {"passed": 1, "total": 1},
        "steps": 1,
        "tokens_in": 10,
        "tokens_out": 2,
        "detail": "",
    }


def test_mixed_task_is_flaky() -> None:
    rows = [_row("t1", 1, True), _row("t1", 2, False), _row("t1", 3, True)]

    task = analyze_tasks(rows)[0]

    assert task.flaky is True
    assert task.resolved == 2
    assert task.repeats == 3


def test_all_pass_or_all_fail_is_not_flaky() -> None:
    rows = [
        _row("pass", 1, True),
        _row("pass", 2, True),
        _row("fail", 1, False),
        _row("fail", 2, False),
    ]

    assert not any(task.flaky for task in analyze_tasks(rows))


def test_single_repeat_is_not_flagged() -> None:
    assert analyze_tasks([_row("t1", 1, True)])[0].flaky is False


def test_partial_test_variance_is_flaky() -> None:
    first = _row("t1", 1, False)
    second = _row("t1", 2, False)
    second["f2p"] = {"passed": 1, "total": 2}
    second["p2p"] = {"passed": 1, "total": 2}

    assert analyze_tasks([first, second])[0].flaky is True


def test_infra_error_rate() -> None:
    rows = [
        _row("t1", 1, True),
        _row("t2", 1, False, outcome="infra_error"),
    ]

    assert infra_error_rate(rows) == 0.5
    assert infra_error_rate([]) is None


def test_flaky_json_and_report(tmp_path: Path) -> None:
    rows = [_row("t1", 1, True), _row("t1", 2, False)]
    path = tmp_path / "flaky.json"

    write_flaky_json(rows, path)
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["flaky_tasks"] == ["t1"]
    assert payload["infra_error_rate"] == 0.0

    report_path = tmp_path / "report.md"
    write_report(
        rows,
        {
            "run_id": "run_test",
            "agent": "baseline",
            "model": "fake",
            "harness_commit": "abc",
            "task_set_version": "v1",
            "repeats": 2,
            "started_at": "2026-11-30T00:00:00Z",
        },
        report_path,
    )
    text = report_path.read_text(encoding="utf-8")
    assert "### Flaky tasks" in text
    assert "| t1 | 2 | 1 | resolved, failed_tests | yes |" in text
    assert "infra_error rate" in text