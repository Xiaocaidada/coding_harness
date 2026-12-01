"""Planner execution and budget subtraction for a single eval case."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from coding_harness.runtime.model import ModelConfig
from coding_harness.runtime.planner import PlannerConfig, PlannerResult, run_planner
from coding_harness.runtime.trace import TraceRecorder

from .models import Task


def budget_after_planner(task: Task, planner: PlannerResult) -> Task:
    budget = task.budget
    return replace(
        task,
        budget=replace(
            budget,
            wall_seconds=max(
                0, budget.wall_seconds - planner.wall_ms // 1000
            ),
            max_tokens=max(
                1,
                budget.max_tokens - planner.tokens_in - planner.tokens_out,
            ),
            max_cost_usd=max(
                0.0, budget.max_cost_usd - planner.cost_usd
            ),
        ),
    )


@dataclass(frozen=True)
class PlannerOutcome:
    task: Task
    plan_text: str | None
    status: str = "disabled"
    valid: bool = False
    fallback: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    wall_ms: int = 0
    attempts: int = 0
    plan_sha: str = ""
    error: str = ""
    trace_rel: str | None = None


def run_planner_flow(
    task: Task,
    workspace: Path,
    model_config: ModelConfig,
    *,
    trace_dir: Path,
    output_dir: Path,
    session_id: str,
) -> PlannerOutcome:
    recorder = TraceRecorder(trace_dir / "planner", session_id)
    result: PlannerResult | None = None
    error = ""
    try:
        result = run_planner(
            task,
            workspace,
            model_config,
            config=PlannerConfig(
                token_budget=min(8_000, task.budget.max_tokens),
                wall_budget_ms=min(
                    120_000, task.budget.wall_seconds * 1000
                ),
            ),
            trace=recorder,
        )
    except Exception as exc:  # noqa: BLE001 - planner fallback
        error = f"{type(exc).__name__}: {exc}"
    finally:
        recorder.close()
    trace_rel = recorder.events_path.relative_to(output_dir).as_posix()
    if result is None:
        return PlannerOutcome(
            task=task,
            plan_text=None,
            status="error",
            fallback=True,
            error=error,
            trace_rel=trace_rel,
        )
    return PlannerOutcome(
        task=budget_after_planner(task, result),
        plan_text=result.plan_text if result.valid else None,
        status=result.status,
        valid=result.valid,
        fallback=result.fallback,
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        cost_usd=result.cost_usd,
        wall_ms=result.wall_ms,
        attempts=result.attempts,
        plan_sha=result.plan_sha,
        error=result.error,
        trace_rel=trace_rel,
    )