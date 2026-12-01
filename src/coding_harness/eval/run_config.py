"""Create or resume a run directory and its config."""

from __future__ import annotations

import json
import secrets
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from coding_harness.runtime.model import ModelConfig
from coding_harness.runtime.pricing import PRICING_VERSION

from .loader import REPO_ROOT
from .models import Task
from .results_file import load_results_file


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def harness_commit() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return completed.stdout.strip() if completed.returncode == 0 else "uncommitted"


def task_set_version(tasks: list[Task]) -> str:
    keys = "\n".join(sorted(task.task_set_key for task in tasks))
    return sha256(keys.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PreparedRun:
    output_dir: Path
    config: dict
    run_id: str
    tasks: list[Task]
    repeats: int
    max_steps: int | None
    context_window: int
    approval_mode: str
    planner: bool
    results: list[dict]


def prepare_run(
    tasks: list[Task],
    *,
    agent: str,
    repeats: int,
    output_root: Path,
    baseline_config: ModelConfig | None,
    max_steps: int | None,
    context_window: int,
    resume_dir: Path | None,
    approval_mode: str | None,
    split: str,
    planner: bool,
) -> PreparedRun:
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
        loaded = load_results_file(output_dir / "results.jsonl")
        results = [
            row
            for row in loaded
            if row.get("resolved") is True
            or row.get("agent_end_reason") == "completed"
        ]
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        run_id = f"run_{stamp}_{secrets.token_hex(2)}"
        output_dir = (output_root / run_id).resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        approval_mode = approval_mode or "full_auto"
        config = {
            "run_id": run_id,
            "agent": agent,
            "task_set_version": task_set_version(tasks),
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
            "harness_commit": harness_commit(),
            "repeats": repeats,
            "seed": baseline_config.seed if baseline_config else 0,
            "max_steps": max_steps,
            "context_window": context_window,
            "approval_mode": approval_mode,
            "split": split,
            "planner": planner,
            "pricing_version": PRICING_VERSION,
            "started_at": utc_now(),
        }
        (output_dir / "config.json").write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        results = []

    return PreparedRun(
        output_dir=output_dir,
        config=config,
        run_id=run_id,
        tasks=tasks,
        repeats=repeats,
        max_steps=max_steps,
        context_window=context_window,
        approval_mode=approval_mode,
        planner=planner,
        results=results,
    )