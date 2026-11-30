"""M0 evaluation runner: solve in Docker, grade in a fresh workspace."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from coding_harness.runtime.metrics import (
    cache_hit_ratio,
    retrieval_hit_rate,
    token_drift,
    truncation_rate,
)
from coding_harness.runtime.model import ModelConfig
from coding_harness.runtime.planner import PlannerConfig, PlannerResult, run_planner
from coding_harness.runtime.pricing import PRICING_VERSION
from coding_harness.runtime.trace import TraceRecorder

from .fake_trace import write_fake_trace
from .flaky import write_flaky_json
from .grading import GradeResult, grade_task
from .loader import REPO_ROOT
from .models import Outcome, Task
from .patch import parse_patch_paths, validate_patch
from .report import write_report
from .sandbox import DockerSandbox
from .workspace import (
    capture_patch,
    copy_repo,
    fs_snapshot_sha,
    remove_harness_dir,
)


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    output_dir: Path
    results: list[dict]
    config: dict


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _harness_commit() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.stdout.strip() if completed.returncode == 0 else "uncommitted"


def _task_set_version(tasks: list[Task]) -> str:
    keys = "\n".join(sorted(task.task_set_key for task in tasks))
    return sha256(keys.encode("utf-8")).hexdigest()


def _budget_after_planner(task: Task, planner: PlannerResult) -> Task:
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


def _patch_stats(patch_text: str) -> dict[str, int]:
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
    return {"files": len(parse_patch_paths(patch_text)), "added": added, "removed": removed}


def _verify_results_file(path: Path, expected_rows: int) -> None:
    """Fail loudly if a results file is truncated, padded, or unparsable."""
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise RuntimeError(f"{path}: contains NUL bytes")
    lines = raw.splitlines()
    if len(lines) != expected_rows:
        raise RuntimeError(
            f"{path}: expected {expected_rows} rows, found {len(lines)}"
        )
    for index, line in enumerate(lines, 1):
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"{path}: row {index} is not valid JSON: {exc}") from exc
        if not isinstance(row, dict) or "run_id" not in row or "task_id" not in row:
            raise RuntimeError(f"{path}: row {index} is not a result object")


def _write_results_file(path: Path, results: list[dict]) -> None:
    partial_path = path.with_name(f".{path.name}.tmp")
    with partial_path.open("w", encoding="utf-8", newline="\n") as handle:
        for result in results:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    _verify_results_file(partial_path, len(results))
    os.replace(partial_path, path)


def _load_results_file(path: Path) -> list[dict]:
    if not path.exists():
        return []
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise RuntimeError(f"{path}: contains NUL bytes")
    rows = []
    for index, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"{path}: row {index} is not valid JSON: {exc}") from exc
        if not isinstance(row, dict) or "task_id" not in row or "repeat" not in row:
            raise RuntimeError(f"{path}: row {index} is not a result object")
        rows.append(row)
    return rows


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

    if resume_dir is not None:
        output_dir = resume_dir.resolve()
        config_path = output_dir / "config.json"
        if not config_path.is_file():
            raise FileNotFoundError(f"missing run config: {config_path}")
        config = json.loads(config_path.read_text(encoding="utf-8"))
        run_id = str(config["run_id"])
        if agent != config.get("agent"):
            raise ValueError(
                f"resume agent mismatch: requested {agent}, run used {config.get('agent')}"
            )
        wanted = set(config.get("task_ids", []))
        tasks = [task for task in tasks if task.id in wanted]
        repeats = int(config.get("repeats", repeats))
        if max_steps is None:
            max_steps = config.get("max_steps")
        context_window = int(config.get("context_window", context_window))
        if approval_mode is None:
            approval_mode = config.get("approval_mode", "full_auto")
        planner = bool(config.get("planner", planner))
        loaded = _load_results_file(output_dir / "results.jsonl")
        results = [
            row
            for row in loaded
            if row.get("resolved") is True
            or row.get("agent_end_reason") == "completed"
        ]
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        run_id = f"run_{stamp}_{secrets.token_hex(2)}"
        output_dir = (output_root / run_id).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        approval_mode = approval_mode or "full_auto"
        config = {
            "run_id": run_id,
            "agent": agent,
            "task_set_version": _task_set_version(tasks),
            "task_ids": [task.id for task in tasks],
            "model": baseline_config.model if baseline_config else f"fake:{agent}",
            "model_config": (
                {
                    "base_url": baseline_config.base_url,
                    "model": baseline_config.model,
                    "temperature": baseline_config.temperature,
                    "max_output_tokens": baseline_config.max_output_tokens,
                    "seed": baseline_config.seed,
                    "no_think": baseline_config.no_think,
                    "provider": baseline_config.provider,
                    "tool_mode": baseline_config.tool_mode,
                    "request_interval": baseline_config.request_interval,
                }
                if baseline_config
                else None
            ),
            "harness_commit": _harness_commit(),
            "repeats": repeats,
            "seed": baseline_config.seed if baseline_config else 0,
            "max_steps": max_steps,
            "context_window": context_window,
            "approval_mode": approval_mode,
            "split": split,
            "planner": planner,
            "pricing_version": PRICING_VERSION,
            "started_at": _utc_now(),
        }
        (output_dir / "config.json").write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        results = []

    results_path = output_dir / "results.jsonl"
    completed = {(row["task_id"], int(row["repeat"])) for row in results}
    for task in tasks:
        for repeat in range(1, repeats + 1):
            if (task.id, repeat) in completed:
                continue
            result = _run_one(
                task=task,
                repeat=repeat,
                agent=agent,
                sandbox=sandbox,
                output_dir=output_dir,
                run_id=run_id,
                baseline_config=baseline_config,
                max_steps=max_steps,
                context_window=context_window,
                resume=resume_dir is not None,
                approval_mode=approval_mode or "full_auto",
                approval_handler=approval_handler,
                planner=planner,
            )
            results.append(result)
            _write_results_file(results_path, results)

    write_report(
        results=results,
        config=config,
        path=output_dir / "report.md",
    )
    write_flaky_json(results, output_dir / "flaky.json")
    return RunSummary(run_id=run_id, output_dir=output_dir, results=results, config=config)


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
    steps = 0
    tool_calls = 0
    tool_errors = 0
    duplicate_calls = 0
    tokens_in = 0
    tokens_out = 0
    cost_usd = 0.0
    pricing_version = "n/a"
    estimated_input = 0
    actual_input = 0
    cached_tokens = 0
    expected_hit_tokens = 0
    cached_tokens_reported = False
    truncated_results = 0
    tool_result_total = 0
    retrieved_files = 0
    retrieval_hits = 0
    compactions = 0
    tokenizer_id = "n/a"
    end_reason = ""
    trace_rel: str | None = None
    planner_status = "disabled"
    planner_valid = False
    planner_fallback = False
    planner_tokens_in = 0
    planner_tokens_out = 0
    planner_cost_usd = 0.0
    planner_wall_ms = 0
    planner_attempts = 0
    planner_plan_sha = ""
    planner_error = ""
    planner_trace_rel: str | None = None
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
            planner_result = None
            if planner:
                planner_trace_dir = trace_dir / "planner"
                planner_session_id = (
                    f"{run_id}-{task.id}-r{repeat}-planner"
                )
                recorder = TraceRecorder(
                    planner_trace_dir, planner_session_id
                )
                try:
                    planner_result = run_planner(
                        task,
                        solve_workspace,
                        baseline_config,
                        config=PlannerConfig(
                            token_budget=min(
                                8_000, task.budget.max_tokens
                            ),
                            wall_budget_ms=min(
                                120_000, task.budget.wall_seconds * 1000
                            ),
                        ),
                        trace=recorder,
                    )
                except Exception as exc:  # noqa: BLE001 - planner fallback
                    planner_status = "error"
                    planner_fallback = True
                    planner_error = f"{type(exc).__name__}: {exc}"
                finally:
                    recorder.close()
                if planner_result is not None:
                    planner_status = planner_result.status
                    planner_valid = planner_result.valid
                    planner_fallback = planner_result.fallback
                    planner_tokens_in = planner_result.tokens_in
                    planner_tokens_out = planner_result.tokens_out
                    planner_cost_usd = planner_result.cost_usd
                    planner_wall_ms = planner_result.wall_ms
                    planner_attempts = planner_result.attempts
                    planner_plan_sha = planner_result.plan_sha
                    planner_error = planner_result.error
                    executor_task = _budget_after_planner(
                        task, planner_result
                    )
                    plan_text = (
                        planner_result.plan_text
                        if planner_result.valid
                        else None
                    )
                planner_trace_rel = recorder.events_path.relative_to(
                    output_dir
                ).as_posix()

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
                        harness_commit=_harness_commit(),
                        approval_mode=approval_mode,
                        approval_handler=approval_handler,
                        plan=plan_text,
                    )
                )
            finally:
                service.close()
            answer = baseline_result.answer
            solve_ms = baseline_result.duration_ms + planner_wall_ms
            steps = baseline_result.steps
            tool_calls = baseline_result.tool_calls
            tool_errors = baseline_result.tool_errors
            duplicate_calls = baseline_result.duplicate_calls
            tokens_in = baseline_result.tokens_in + planner_tokens_in
            tokens_out = baseline_result.tokens_out + planner_tokens_out
            cost_usd = baseline_result.cost_usd + planner_cost_usd
            pricing_version = baseline_result.pricing_version
            estimated_input = baseline_result.estimated_input
            actual_input = baseline_result.actual_input
            cached_tokens = baseline_result.cached_tokens
            expected_hit_tokens = baseline_result.expected_hit_tokens
            cached_tokens_reported = baseline_result.cached_tokens_reported
            truncated_results = baseline_result.truncated_results
            tool_result_total = baseline_result.tool_results
            retrieved_files = baseline_result.retrieved_files
            retrieval_hits = baseline_result.retrieval_hits
            compactions = baseline_result.compactions
            tokenizer_id = baseline_result.tokenizer_id
            end_reason = baseline_result.end_reason
            trace_rel = baseline_result.trace_path.relative_to(output_dir).as_posix()
            if baseline_result.end_reason == "error":
                raise RuntimeError(baseline_result.answer or "baseline model error")
            remove_harness_dir(solve_workspace)
            patch_text = capture_patch(solve_workspace) or ""
        else:
            answer, patch_text, solve_ms = _solve(task, sandbox, agent, solve_workspace)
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
            end_reason = "completed"

        grade_workspace = output_dir / "grade" / task.id / f"r{repeat}"
        grade_workspace.mkdir(parents=True, exist_ok=True)
        grade = grade_task(task, sandbox, patch_text, answer, grade_workspace)
        detail = grade.detail
        if end_reason == "budget_exhausted":
            grade = GradeResult(
                Outcome.BUDGET_EXHAUSTED,
                False,
                detail=answer or "agent budget exhausted",
            )
            detail = grade.detail
    except Exception as exc:  # noqa: BLE001 - every failure becomes a result row
        grade = GradeResult(Outcome.INFRA_ERROR, False, detail=str(exc))
        detail = str(exc)
        end_reason = "infra_error"

    check = validate_patch(
        patch_text,
        task.grading.allowed_paths,
        task.grading.forbidden_paths,
        allow_empty=True,
    )
    wall_ms = int((time.monotonic() - started) * 1000)
    return {
        "run_id": run_id,
        "task_id": task.id,
        "task_version": task.version,
        "category": task.category,
        "holdout": task.holdout,
        "repeat": repeat,
        "model": model_name,
        "harness_commit": _harness_commit(),
        "seed": baseline_config.seed if baseline_config else 0,
        "outcome": grade.outcome.value,
        "resolved": grade.resolved,
        "f2p": {"passed": grade.f2p_passed, "total": grade.f2p_total},
        "p2p": {"passed": grade.p2p_passed, "total": grade.p2p_total},
        "steps": steps,
        "tool_calls": tool_calls,
        "tool_errors": tool_errors,
        "duplicate_calls": duplicate_calls,
        "invalid_tool_calls": 0,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_usd": cost_usd,
        "pricing_version": pricing_version,
        "estimated_input": estimated_input,
        "actual_input": actual_input,
        "token_drift": token_drift(estimated_input, actual_input),
        "cached_tokens": cached_tokens,
        "expected_hit_tokens": expected_hit_tokens,
        "cached_tokens_reported": cached_tokens_reported,
        "cache_hit_ratio": (
            cache_hit_ratio(cached_tokens, expected_hit_tokens)
            if cached_tokens_reported
            else None
        ),
        "truncated_results": truncated_results,
        "tool_results": tool_result_total,
        "truncation_rate": truncation_rate(
            truncated_results, tool_result_total
        ),
        "retrieved_files": retrieved_files,
        "retrieval_hits": retrieval_hits,
        "retrieval_hit_rate": retrieval_hit_rate(
            retrieval_hits, retrieved_files
        ),
        "compactions": compactions,
        "tokenizer_id": tokenizer_id,
        "wall_ms": wall_ms,
        "solve_ms": solve_ms,
        "patch": {"valid": check.ok, **_patch_stats(patch_text)},
        "workspace_snapshot_sha": snapshot,
        "failure_codes": [] if grade.resolved else [grade.outcome.value],
        "agent_end_reason": end_reason,
        "planner_status": planner_status,
        "planner_valid": planner_valid,
        "planner_fallback": planner_fallback,
        "planner_tokens_in": planner_tokens_in,
        "planner_tokens_out": planner_tokens_out,
        "planner_cost_usd": planner_cost_usd,
        "planner_wall_ms": planner_wall_ms,
        "planner_attempts": planner_attempts,
        "planner_plan_sha": planner_plan_sha,
        "planner_error": planner_error,
        "planner_trace_path": planner_trace_rel,
        "trace_path": trace_rel,
        "detail": detail,
    }