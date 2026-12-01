"""Assemble one ``results.jsonl`` row."""

from __future__ import annotations

from dataclasses import dataclass

from coding_harness.runtime.metrics import (
    cache_hit_ratio,
    retrieval_hit_rate,
    token_drift,
    truncation_rate,
)

from .grading import GradeResult
from .models import Task
from .patch import parse_patch_paths, validate_patch
from .planner_flow import PlannerOutcome


@dataclass
class RunMetrics:
    steps: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    duplicate_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    pricing_version: str = "n/a"
    estimated_input: int = 0
    actual_input: int = 0
    cached_tokens: int = 0
    expected_hit_tokens: int = 0
    cached_tokens_reported: bool = False
    truncated_results: int = 0
    tool_result_total: int = 0
    retrieved_files: int = 0
    retrieval_hits: int = 0
    compactions: int = 0
    tokenizer_id: str = "n/a"
    end_reason: str = ""


def patch_stats(patch_text: str) -> dict[str, int]:
    added = sum(
        1
        for line in patch_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    removed = sum(
        1
        for line in patch_text.splitlines()
        if line.startswith("-") and not line.startswith("---")
    )
    return {
        "files": len(parse_patch_paths(patch_text)),
        "added": added,
        "removed": removed,
    }


def build_result_row(
    *,
    run_id: str,
    task: Task,
    repeat: int,
    model_name: str,
    harness_commit: str,
    seed: int | None,
    grade: GradeResult,
    metrics: RunMetrics,
    planner: PlannerOutcome,
    patch_text: str,
    wall_ms: int,
    solve_ms: int,
    snapshot: str,
    trace_rel: str | None,
    detail: str,
) -> dict:
    check = validate_patch(
        patch_text,
        task.grading.allowed_paths,
        task.grading.forbidden_paths,
        allow_empty=True,
    )
    return {
        "run_id": run_id,
        "task_id": task.id,
        "task_version": task.version,
        "category": task.category,
        "holdout": task.holdout,
        "repeat": repeat,
        "model": model_name,
        "harness_commit": harness_commit,
        "seed": seed,
        "outcome": grade.outcome.value,
        "resolved": grade.resolved,
        "f2p": {"passed": grade.f2p_passed, "total": grade.f2p_total},
        "p2p": {"passed": grade.p2p_passed, "total": grade.p2p_total},
        "steps": metrics.steps,
        "tool_calls": metrics.tool_calls,
        "tool_errors": metrics.tool_errors,
        "duplicate_calls": metrics.duplicate_calls,
        "invalid_tool_calls": 0,
        "tokens_in": metrics.tokens_in,
        "tokens_out": metrics.tokens_out,
        "cost_usd": metrics.cost_usd,
        "pricing_version": metrics.pricing_version,
        "estimated_input": metrics.estimated_input,
        "actual_input": metrics.actual_input,
        "token_drift": token_drift(metrics.estimated_input, metrics.actual_input),
        "cached_tokens": metrics.cached_tokens,
        "expected_hit_tokens": metrics.expected_hit_tokens,
        "cached_tokens_reported": metrics.cached_tokens_reported,
        "cache_hit_ratio": (
            cache_hit_ratio(metrics.cached_tokens, metrics.expected_hit_tokens)
            if metrics.cached_tokens_reported
            else None
        ),
        "truncated_results": metrics.truncated_results,
        "tool_results": metrics.tool_result_total,
        "truncation_rate": truncation_rate(
            metrics.truncated_results, metrics.tool_result_total
        ),
        "retrieved_files": metrics.retrieved_files,
        "retrieval_hits": metrics.retrieval_hits,
        "retrieval_hit_rate": retrieval_hit_rate(
            metrics.retrieval_hits, metrics.retrieved_files
        ),
        "compactions": metrics.compactions,
        "tokenizer_id": metrics.tokenizer_id,
        "wall_ms": wall_ms,
        "solve_ms": solve_ms,
        "patch": {"valid": check.ok, **patch_stats(patch_text)},
        "workspace_snapshot_sha": snapshot,
        "failure_codes": [] if grade.resolved else [grade.outcome.value],
        "agent_end_reason": metrics.end_reason,
        "planner_status": planner.status,
        "planner_valid": planner.valid,
        "planner_fallback": planner.fallback,
        "planner_tokens_in": planner.tokens_in,
        "planner_tokens_out": planner.tokens_out,
        "planner_cost_usd": planner.cost_usd,
        "planner_wall_ms": planner.wall_ms,
        "planner_attempts": planner.attempts,
        "planner_plan_sha": planner.plan_sha,
        "planner_error": planner.error,
        "planner_trace_path": planner.trace_rel,
        "trace_path": trace_rel,
        "detail": detail,
    }