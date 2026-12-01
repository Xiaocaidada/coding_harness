from pathlib import Path

import pytest

from coding_harness.eval import planner_flow
from coding_harness.eval.grading import GradeResult
from coding_harness.eval.loader import REPO_ROOT, load_task
from coding_harness.eval.models import Outcome, Task
from coding_harness.eval.planner_flow import PlannerOutcome, run_planner_flow
from coding_harness.eval.result_row import RunMetrics, build_result_row
from coding_harness.eval.results_file import (
    load_results_file,
    verify_results_file,
    write_results_file,
)
from coding_harness.eval.run_config import prepare_run
from coding_harness.runtime.model import ModelConfig
from coding_harness.runtime.planner import PlannerResult

TASK_ID = "py-bugfix-0007"


def _task() -> Task:
    return load_task(REPO_ROOT / "tasks" / TASK_ID)


def _model_config() -> ModelConfig:
    return ModelConfig(base_url="http://localhost:1/v1", model="m")


def _prepare(tmp_path: Path, **overrides):
    kwargs = {
        "agent": "reference",
        "repeats": 1,
        "output_root": tmp_path,
        "baseline_config": None,
        "max_steps": 3,
        "context_window": 4_096,
        "resume_dir": None,
        "approval_mode": None,
        "split": "dev",
        "planner": False,
    }
    kwargs.update(overrides)
    return prepare_run([_task()], **kwargs)


def test_results_file_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    rows = [{"run_id": "r", "task_id": "t1", "repeat": 1}]

    write_results_file(path, rows)

    assert load_results_file(path) == rows
    verify_results_file(path, 1)
    assert load_results_file(tmp_path / "missing.jsonl") == []


def test_results_file_roundtrip_multiple_rows(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    rows = [
        {"run_id": "r", "task_id": "t1", "repeat": 1},
        {"run_id": "r", "task_id": "t2", "repeat": 1},
    ]

    write_results_file(path, rows)

    assert load_results_file(path) == rows
    verify_results_file(path, 2)


def test_prepare_run_creates_config(tmp_path: Path) -> None:
    prepared = _prepare(tmp_path)

    assert prepared.run_id.startswith("run_")
    assert (prepared.output_dir / "config.json").is_file()
    assert prepared.config["agent"] == "reference"
    assert prepared.config["task_ids"] == [TASK_ID]
    assert prepared.config["max_steps"] == 3
    assert prepared.config["approval_mode"] == "full_auto"
    assert prepared.results == []


def test_prepare_run_resume_filters_completed_rows(tmp_path: Path) -> None:
    created = _prepare(tmp_path)
    results_path = created.output_dir / "results.jsonl"
    write_results_file(
        results_path,
        [
            {"run_id": created.run_id, "task_id": TASK_ID, "repeat": 1, "resolved": True},
            {
                "run_id": created.run_id,
                "task_id": TASK_ID,
                "repeat": 2,
                "resolved": False,
                "agent_end_reason": "max_steps",
            },
        ],
    )

    resumed = _prepare(
        tmp_path, agent="reference", resume_dir=created.output_dir
    )

    assert resumed.run_id == created.run_id
    assert len(resumed.results) == 1
    assert resumed.results[0]["repeat"] == 1
    assert resumed.repeats == 1
    assert resumed.max_steps == 3


def test_prepare_run_resume_rejects_agent_mismatch(tmp_path: Path) -> None:
    created = _prepare(tmp_path)

    with pytest.raises(ValueError, match="resume agent mismatch"):
        _prepare(tmp_path, agent="noop", resume_dir=created.output_dir)


def test_prepare_run_resume_requires_config(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="missing run config"):
        _prepare(tmp_path, resume_dir=tmp_path / "nope")


def test_planner_flow_success_subtracts_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _task()
    planner_result = PlannerResult(
        plan={"steps": []},
        plan_text="plan text",
        plan_sha="abc",
        valid=True,
        fallback=False,
        status="ok",
        tokens_in=10,
        tokens_out=5,
        cost_usd=0.01,
        wall_ms=2_000,
        attempts=1,
    )

    def fake_run_planner(*args, **kwargs):
        return planner_result

    monkeypatch.setattr(planner_flow, "run_planner", fake_run_planner)

    outcome = run_planner_flow(
        task,
        tmp_path,
        _model_config(),
        trace_dir=tmp_path / "trace",
        output_dir=tmp_path,
        session_id="s_planner",
    )

    assert outcome.status == "ok"
    assert outcome.valid is True
    assert outcome.plan_text == "plan text"
    assert outcome.tokens_in == 10
    assert outcome.tokens_out == 5
    assert outcome.trace_rel == "trace/planner/events.jsonl"
    assert (tmp_path / outcome.trace_rel).is_file()
    assert outcome.task.budget.max_tokens == task.budget.max_tokens - 15
    assert outcome.task.budget.wall_seconds == task.budget.wall_seconds - 2


def test_planner_flow_falls_back_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = _task()

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(planner_flow, "run_planner", boom)

    outcome = run_planner_flow(
        task,
        tmp_path,
        _model_config(),
        trace_dir=tmp_path / "trace",
        output_dir=tmp_path,
        session_id="s_planner",
    )

    assert outcome.status == "error"
    assert outcome.fallback is True
    assert outcome.valid is False
    assert outcome.plan_text is None
    assert outcome.error == "RuntimeError: boom"
    assert outcome.task == task
    assert outcome.trace_rel == "trace/planner/events.jsonl"


def test_build_result_row_keeps_field_order() -> None:
    task = _task()
    grade = GradeResult(Outcome.RESOLVED, True, f2p_passed=1, f2p_total=1)
    row = build_result_row(
        run_id="run_test",
        task=task,
        repeat=1,
        model_name="fake:reference",
        harness_commit="abc1234",
        seed=0,
        grade=grade,
        metrics=RunMetrics(steps=2, tool_calls=1, end_reason="completed"),
        planner=PlannerOutcome(task=task, plan_text=None),
        patch_text="",
        wall_ms=100,
        solve_ms=50,
        snapshot="snap",
        trace_rel="traces/t/r1/events.jsonl",
        detail="",
    )

    assert list(row) == [
        "run_id",
        "task_id",
        "task_version",
        "category",
        "holdout",
        "repeat",
        "model",
        "harness_commit",
        "seed",
        "outcome",
        "resolved",
        "f2p",
        "p2p",
        "steps",
        "tool_calls",
        "tool_errors",
        "duplicate_calls",
        "invalid_tool_calls",
        "tokens_in",
        "tokens_out",
        "cost_usd",
        "pricing_version",
        "estimated_input",
        "actual_input",
        "token_drift",
        "cached_tokens",
        "expected_hit_tokens",
        "cached_tokens_reported",
        "cache_hit_ratio",
        "truncated_results",
        "tool_results",
        "truncation_rate",
        "retrieved_files",
        "retrieval_hits",
        "retrieval_hit_rate",
        "compactions",
        "tokenizer_id",
        "wall_ms",
        "solve_ms",
        "patch",
        "workspace_snapshot_sha",
        "failure_codes",
        "agent_end_reason",
        "planner_status",
        "planner_valid",
        "planner_fallback",
        "planner_tokens_in",
        "planner_tokens_out",
        "planner_cost_usd",
        "planner_wall_ms",
        "planner_attempts",
        "planner_plan_sha",
        "planner_error",
        "planner_trace_path",
        "trace_path",
        "detail",
    ]
    assert row["resolved"] is True
    assert row["failure_codes"] == []
    assert row["agent_end_reason"] == "completed"
    assert row["planner_status"] == "disabled"