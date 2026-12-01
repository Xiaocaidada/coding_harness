"""Baseline agent loop facade.

The implementation lives in ``session_runner`` / ``session_setup``. This
module keeps the historical import path and injects the dependencies that
tests patch through ``coding_harness.runtime.loop``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from coding_harness.eval.models import Task
from coding_harness.eval.sandbox import DockerSandbox
from coding_harness.eval.workspace import fs_snapshot_sha

from .actions import _git_info
from .model import ChatClient, ModelConfig
from .policy import PolicyDecision
from .pricing import estimate_cost
from .session_runner import BaselineResult, run_baseline_impl
from .tools import BaselineTools

__all__ = ["BaselineResult", "run_baseline"]


def run_baseline(
    task: Task,
    workspace: Path,
    trace_dir: Path,
    model_config: ModelConfig,
    sandbox: DockerSandbox,
    *,
    run_id: str = "",
    max_steps: int | None = None,
    context_window: int = 32_768,
    resume: bool = False,
    harness_commit: str = "uncommitted",
    approval_mode: str = "full_auto",
    approval_handler: Callable[
        [PolicyDecision, str, str, dict], bool
    ]
    | None = None,
    session_id_hint: str | None = None,
    cancel_event: threading.Event | None = None,
    stop_reason: str | Callable[[], str] = "cancelled",
    event_sink: Callable[[dict], None] | None = None,
    plan: str | None = None,
) -> BaselineResult:
    return run_baseline_impl(
        task,
        workspace,
        trace_dir,
        model_config,
        sandbox,
        run_id=run_id,
        max_steps=max_steps,
        context_window=context_window,
        resume=resume,
        harness_commit=harness_commit,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        session_id_hint=session_id_hint,
        cancel_event=cancel_event,
        stop_reason=stop_reason,
        event_sink=event_sink,
        plan=plan,
        client_factory=ChatClient,
        tools_factory=BaselineTools,
        git_info=_git_info,
        snapshot=fs_snapshot_sha,
        cost_estimator=estimate_cost,
    )