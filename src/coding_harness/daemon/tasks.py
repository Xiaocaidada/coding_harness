"""Task construction and the restart loader for daemon sessions."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from coding_harness.eval.models import Budget, Grading, Setup, Task
from coding_harness.runtime.model import ModelConfig
from coding_harness.service import SessionSpec
from coding_harness.service.registry import RegistryEntry
from coding_harness.service.task_meta import snapshot_task, task_from_snapshot

from .config import DaemonConfig

__all__ = [
    "build_repo_task",
    "make_spec_loader",
    "snapshot_task",
    "task_from_snapshot",
]


def build_repo_task(
    repo_name: str,
    goal: str,
    *,
    image: str,
    wall_seconds: int,
    max_steps: int,
    max_tokens: int,
    max_cost_usd: float,
    workspace_root: Path,
) -> Task:
    return Task(
        id=repo_name,
        version=1,
        category="repo-session",
        source="local",
        language="python",
        repo_url="",
        base_commit="",
        commit_date="",
        image=image,
        issue=goal,
        setup=Setup(install=(), test_cmd="python -m pytest -q"),
        grading=Grading(
            mode="tests",
            pass_to_pass=(),
            allowed_paths=("**",),
            forbidden_paths=(),
        ),
        budget=Budget(
            wall_seconds=wall_seconds,
            max_steps=max_steps,
            max_tokens=max_tokens,
            max_cost_usd=max_cost_usd,
        ),
        difficulty="medium",
        holdout=False,
        root=workspace_root,
        raw={"session_kind": "repo"},
    )


def make_spec_loader(
    config: DaemonConfig,
) -> Callable[[RegistryEntry, dict], SessionSpec]:
    def load(entry: RegistryEntry, meta: dict) -> SessionSpec:
        snapshot = meta.get("task_snapshot")
        if not snapshot:
            raise ValueError(f"session {entry.session_id} has no task snapshot")
        task = task_from_snapshot(snapshot)
        model_meta = meta.get("model_config") or {}
        model_config = ModelConfig(
            base_url=str(model_meta.get("base_url", config.model_config.base_url)),
            model=str(model_meta.get("model", config.model_config.model)),
            api_key=config.model_config.api_key,
            temperature=float(
                model_meta.get("temperature", config.model_config.temperature)
            ),
            max_output_tokens=int(
                model_meta.get(
                    "max_output_tokens", config.model_config.max_output_tokens
                )
            ),
            seed=model_meta.get("seed", config.model_config.seed),
            no_think=bool(
                model_meta.get("no_think", config.model_config.no_think)
            ),
            provider=str(
                model_meta.get("provider", config.model_config.provider)
            ),
            tool_mode=str(
                model_meta.get("tool_mode", config.model_config.tool_mode)
            ),
            request_interval=float(
                model_meta.get(
                    "request_interval", config.model_config.request_interval
                )
            ),
        )
        return SessionSpec(
            task=task,
            workspace=Path(meta["workspace"]),
            trace_dir=Path(entry.trace_dir),
            model_config=model_config,
            sandbox=config.sandbox_factory(),
            run_id=str(meta.get("run_id", "")),
            max_steps=meta.get("max_steps"),
            context_window=int(meta.get("context_window", 32_768)),
            resume=True,
            harness_commit=str(meta.get("harness_commit", "uncommitted")),
            approval_mode=str(meta.get("approval_mode", "full_auto")),
            approval_timeout_s=config.approval_timeout_s,
            session_id=entry.session_id,
        )

    return load