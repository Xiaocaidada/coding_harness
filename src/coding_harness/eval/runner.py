"""M0 evaluation runner: solve in Docker, grade in a fresh workspace."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from coding_harness.runtime.model import ModelConfig

from .fake_trace import write_fake_trace
from .flaky import write_flaky_json
from .grading import GradeResult, grade_task
from .models import Outcome, Task
from .planner_flow import (
    PlannerOutcome,
    budget_after_planner,
    run_planner_flow,
)
from .report import write_report
from .result_row import RunMetrics, build_result_row
from .results_file import (
    verify_results_file,
    write_results_file,
)
from .run_config import harness_commit, prepare_run
from .sandbox import DockerSandbox
from .workspace import (
    capture_patch,
    copy_repo,
    fs_snapshot_sha,
    remove_harness_dir,
)

# Compatibility aliases for tests and older callers.
_budget_after_planner = budget_after_planner
_verify_results_file = verify_results_file


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    output_dir: Path
    results: list[dict]
    config: dict


def _solve_command(
    task: Task,
    agent: str,
    gold_patch: Path | None,
) -> list[str]:
    command = [
        "python",
        "/opt/agent/entry.py",
        "--mode",
        agent,
        "--task-mode",
        task.grading.mode,
        "--workspace",
        "/workspace/repo",
    ]
    if agent == "reference" and task.grading.mode == "tests":
        if gold_patch is None or not gold_patch.is_file():
            raise FileNotFoundError(f"gold patch missing for {task.id}")
        command += ["--gold-patch", f"/opt/gold/{gold_patch.name}"]
    if agent == "reference" and task.grading.mode == "answers":
        command += ["--expected-answer", task.grading.expected_answers[0]]
    if agent == "reference" and task.grading.mode == "mutation":
        command += ["--reference-tests", "/opt/reference_tests"]
    return command


def _solve(
    task: Task,
    sandbox: DockerSandbox,
    agent: str,
    workspace: Path,
) -> tuple[str, str, int]:
    agent_dir = Path(__file__).resolve().parent / "agents"
    extra_mounts: list[tuple[Path, str]] = [(agent_dir, "/opt/agent")]
    gold_patch: Path | None = None

    if agent == "reference" and task.grading.mode == "tests":
        gold_patch = task.root / "patches" / f"{task.id}-gold.patch"
        extra_mounts.append((gold_patch.parent, "/opt/gold"))
    if agent == "reference" and task.grading.mode == "mutation":
        reference_tests = task.root / "reference_tests"
        if not reference_tests.is_dir():
            raise FileNotFoundError(f"reference tests missing for {task.id}")
        extra_mounts.append((reference_tests, "/opt/reference_tests"))

    command = _solve_command(task, agent, gold_patch)
    result = sandbox.run(
        image=task.image,
        workspace=workspace,
        command=command,
        network=False,
        timeout=min(120, task.budget.wall_seconds),
        extra_mounts=tuple(extra_mounts),
    )
    if result.timed_out or result.returncode != 0:
        raise RuntimeError(
            f"agent failed rc={result.returncode}: {result.stderr.strip()[:500]}"
        )

    answer_path = workspace / ".harness" / "answer.txt"
    answer = answer_path.read_text(encoding="utf-8") if answer_path.is_file() else ""
    remove_harness_dir(workspace)
    return answer, capture_patch(workspace), result.duration_ms


def run_eval(
    tasks: list[Task],
    *,
    agent: str,
    repeats: int,
    output_root: Path,
    sandbox: DockerSandbox | None = None,
    baseline_config: ModelConfig | None = None,
    max_steps: int | None = None,
    context_window: int = 32_768,
    resume_dir: Path | None = None,
    approval_mode: str | None = None,
    approval_handler: Callable[..., bool] | None = None,
    split: str = "dev",
    planner: bool = False,
) -> RunSummary:
    sandbox = sandbox or DockerSandbox()
    if agent == "baseline" and baseline_config is None:
        raise ValueError("baseline agent requires a model configuration")

    prepared = prepare_run(
        tasks,
        agent=agent,
        repeats=repeats,
        output_root=output_root,
        baseline_config=baseline_config,
        max_steps=max_steps,
        context_window=context_window,
        resume_dir=resume_dir,
        approval_mode=approval_mode,
        split=split,
        planner=planner,
    )
    output_dir = prepared.output_dir
    results = prepared.results
    results_path = output_dir / "results.jsonl"
    completed = {(row["task_id"], int(row["repeat"])) for row in results}
    for task in prepared.tasks:
        for repeat in range(1, prepared.repeats + 1):
            if (task.id, repeat) in completed:
                continue
            result = _run_one(
                task=task,
                repeat=repeat,
                agent=agent,
                sandbox=sandbox,
                output_dir=output_dir,
                run_id=prepared.run_id,
                baseline_config=baseline_config,
                max_steps=prepared.max_steps,
                context_window=prepared.context_window,
                resume=resume_dir is not None,
                approval_mode=prepared.approval_mode,
                approval_handler=approval_handler,
                planner=prepared.planner,
            )
            results.append(result)
            write_results_file(results_path, results)

    write_report(
        results=results,
        config=prepared.config,
        path=output_dir / "report.md",
    )
    write_flaky_json(results, output_dir / "flaky.json")
    return RunSummary(
        run_id=prepared.run_id,
        output_dir=output_dir,
        results=results,
        config=prepared.config,
    )


def _run_one(
    *,
    task: Task,
    repeat: int,
    agent: str,
    sandbox: DockerSandbox,
    output_dir: Path,
    run_id: str,
    baseline_config: ModelConfig | None,
    max_steps: int | None,
    context_window: int,
    resume: bool = False,
    approval_mode: str = "full_auto",
    approval_handler: Callable[..., bool] | None = None,
    planner: bool = False,
) -> dict:
    started = time.monotonic()
    solve_ms = 0
    patch_text = ""
    answer = ""
    grade = GradeResult(Outcome.INFRA_ERROR, False)
    detail = ""
    snapshot = ""
    metrics = RunMetrics()
    trace_rel: str | None = None
    planner_outcome = PlannerOutcome(task=task, plan_text=None)
    model_name = baseline_config.model if baseline_config else f"fake:{agent}"

    try:
        solve_workspace = output_dir / "workspaces" / task.id / f"r{repeat}"
        if not (resume and solve_workspace.exists()):
            solve_workspace = copy_repo(task, solve_workspace)
        snapshot = fs_snapshot_sha(solve_workspace)
        trace_dir = output_dir / "traces" / task.id / f"r{repeat}"

        if agent == "baseline":
            from coding_harness.service import HarnessService, SessionSpec

            if baseline_config is None:
                raise ValueError("baseline agent requires a model configuration")

            executor_task = task
            plan_text = None
            if planner:
                planner_outcome = run_planner_flow(
                    task,
                    solve_workspace,
                    baseline_config,
                    trace_dir=trace_dir,
                    output_dir=output_dir,
                    session_id=f"{run_id}-{task.id}-r{repeat}-planner",
                )
                executor_task = planner_outcome.task
                plan_text = planner_outcome.plan_text

            service = HarnessService()
            try:
                baseline_result = service.run_sync(
                    SessionSpec(
                        task=executor_task,
                        workspace=solve_workspace,
                        trace_dir=trace_dir,
                        model_config=baseline_config,
                        sandbox=sandbox,
                        run_id=run_id,
                        max_steps=max_steps,
                        context_window=context_window,
                        resume=resume,
                        harness_commit=harness_commit(),
                        approval_mode=approval_mode,
                        approval_handler=approval_handler,
                        plan=plan_text,
                    )
                )
            finally:
                service.close()
            answer = baseline_result.answer
            solve_ms = baseline_result.duration_ms + planner_outcome.wall_ms
            metrics.steps = baseline_result.steps
            metrics.tool_calls = baseline_result.tool_calls
            metrics.tool_errors = baseline_result.tool_errors
            metrics.duplicate_calls = baseline_result.duplicate_calls
            metrics.tokens_in = (
                baseline_result.tokens_in + planner_outcome.tokens_in
            )
            metrics.tokens_out = (
                baseline_result.tokens_out + planner_outcome.tokens_out
            )
            metrics.cost_usd = (
                baseline_result.cost_usd + planner_outcome.cost_usd
            )
            metrics.pricing_version = baseline_result.pricing_version
            metrics.estimated_input = baseline_result.estimated_input
            metrics.actual_input = baseline_result.actual_input
            metrics.cached_tokens = baseline_result.cached_tokens
            metrics.expected_hit_tokens = baseline_result.expected_hit_tokens
            metrics.cached_tokens_reported = (
                baseline_result.cached_tokens_reported
            )
            metrics.truncated_results = baseline_result.truncated_results
            metrics.tool_result_total = baseline_result.tool_results
            metrics.retrieved_files = baseline_result.retrieved_files
            metrics.retrieval_hits = baseline_result.retrieval_hits
            metrics.compactions = baseline_result.compactions
            metrics.tokenizer_id = baseline_result.tokenizer_id
            metrics.end_reason = baseline_result.end_reason
            trace_rel = baseline_result.trace_path.relative_to(
                output_dir
            ).as_posix()
            if baseline_result.end_reason == "error":
                raise RuntimeError(baseline_result.answer or "baseline model error")
            remove_harness_dir(solve_workspace)
            patch_text = capture_patch(solve_workspace) or ""
        else:
            answer, patch_text, solve_ms = _solve(
                task, sandbox, agent, solve_workspace
            )
            trace_file = write_fake_trace(
                task=task,
                agent=agent,
                workspace=solve_workspace,
                patch_text=patch_text,
                answer=answer,
                trace_dir=trace_dir,
                fs_snapshot=snapshot,
                duration_ms=solve_ms,
            )
            trace_rel = trace_file.relative_to(output_dir).as_posix()
            metrics.end_reason = "completed"

        grade_workspace = output_dir / "grade" / task.id / f"r{repeat}"
        grade_workspace.mkdir(parents=True, exist_ok=True)
        grade = grade_task(task, sandbox, patch_text, answer, grade_workspace)
        detail = grade.detail
        if metrics.end_reason == "budget_exhausted":
            grade = GradeResult(
                Outcome.BUDGET_EXHAUSTED,
                False,
                detail=answer or "agent budget exhausted",
            )
            detail = grade.detail
    except Exception as exc:  # noqa: BLE001 - every failure becomes a result row
        grade = GradeResult(Outcome.INFRA_ERROR, False, detail=str(exc))
        detail = str(exc)
        metrics.end_reason = "infra_error"

    wall_ms = int((time.monotonic() - started) * 1000)
    return build_result_row(
        run_id=run_id,
        task=task,
        repeat=repeat,
        model_name=model_name,
        harness_commit=harness_commit(),
        seed=baseline_config.seed if baseline_config else 0,
        grade=grade,
        metrics=metrics,
        planner=planner_outcome,
        patch_text=patch_text,
        wall_ms=wall_ms,
        solve_ms=solve_ms,
        snapshot=snapshot,
        trace_rel=trace_rel,
        detail=detail,
    )