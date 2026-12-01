"""Session orchestration: prepare, run the loop, build the result."""

from __future__ import annotations

import os
import platform
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from coding_harness import __version__
from coding_harness.eval.models import Task
from coding_harness.eval.sandbox import DockerSandbox
from coding_harness.eval.workspace import fs_snapshot_sha

from .actions import _git_info
from .agent_loop import run_loop
from .model import ChatClient, ModelConfig
from .policy import PolicyDecision
from .pricing import estimate_cost
from .session_finalize import write_answer
from .session_setup import (
    SessionRuntime,
    prepare_session,
    save_checkpoint,
)
from .tools import BaselineTools


@dataclass(frozen=True)
class BaselineResult:
    answer: str
    steps: int
    tool_calls: int
    tool_errors: int
    duplicate_calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    pricing_version: str
    duration_ms: int
    end_reason: str
    trace_path: Path
    estimated_input: int = 0
    actual_input: int = 0
    cached_tokens: int = 0
    expected_hit_tokens: int = 0
    cached_tokens_reported: bool = False
    truncated_results: int = 0
    tool_results: int = 0
    retrieved_files: int = 0
    retrieval_hits: int = 0
    compactions: int = 0
    tokenizer_id: str = ""
    session_id: str = ""


def start_recording(runtime: SessionRuntime, snapshot) -> None:
    if runtime.resumed:
        assert runtime.loaded is not None
        checkpoint_seq = (
            runtime.loaded.state.last_seq or runtime.recorder.seq
        )
        runtime.recorder.checkpoint_loaded(
            runtime.loaded.checkpoint_id, at_seq=checkpoint_seq
        )
        runtime.recorder.session_resumed(
            runtime.loaded.checkpoint_id, from_seq=checkpoint_seq
        )
        runtime.recorder.state_transition(
            "idle", "thinking", turn=1, step=0
        )
    else:
        runtime.recorder.session_started(
            harness_version=__version__,
            harness_commit=runtime.harness_commit,
            model={
                "provider": runtime.model_config.provider,
                "id": runtime.model_config.model,
                "params": runtime.params,
            },
            workspace={
                "cwd": "/workspace/repo",
                "git_branch": runtime.branch,
                "git_commit": runtime.commit,
                "fs_snapshot_sha": snapshot(runtime.workspace),
            },
            runtime={
                "python": platform.python_version(),
                "os": os.name,
            },
            sandbox={"kind": "docker", "image": runtime.task.image},
        )
        runtime.recorder.turn_started(runtime.task.issue)
        runtime.recorder.state_transition(
            "idle", "thinking", turn=1, step=0
        )
        save_checkpoint(runtime, "running", 0)


def run_baseline_impl(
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
    client_factory=ChatClient,
    tools_factory=BaselineTools,
    git_info=_git_info,
    snapshot=fs_snapshot_sha,
    cost_estimator=estimate_cost,
) -> BaselineResult:
    runtime = prepare_session(
        task=task,
        workspace=workspace,
        trace_dir=trace_dir,
        model_config=model_config,
        sandbox=sandbox,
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
        client_factory=client_factory,
        tools_factory=tools_factory,
        git_info=git_info,
        snapshot=snapshot,
    )
    start_recording(runtime, snapshot)
    outcome = run_loop(
        runtime,
        native=model_config.tool_mode == "native",
        cost_estimator=cost_estimator,
    )
    write_answer(workspace, outcome.answer)
    state = runtime.dispatch_state
    return BaselineResult(
        answer=outcome.answer,
        steps=outcome.steps,
        tool_calls=state.tool_calls,
        tool_errors=state.tool_errors,
        duplicate_calls=state.duplicate_calls,
        tokens_in=runtime.tokens_in,
        tokens_out=runtime.tokens_out,
        cost_usd=runtime.cost_usd,
        pricing_version=runtime.pricing_version,
        duration_ms=int((time.monotonic() - runtime.started) * 1000),
        end_reason=outcome.end_reason,
        trace_path=runtime.recorder.events_path,
        estimated_input=outcome.estimated_input,
        actual_input=outcome.actual_input,
        cached_tokens=outcome.cached_tokens,
        expected_hit_tokens=outcome.expected_hit_tokens,
        cached_tokens_reported=outcome.cached_tokens_reported,
        truncated_results=state.truncated_results,
        tool_results=state.tool_result_total,
        retrieved_files=len(state.retrieved_files),
        retrieval_hits=len(state.retrieved_files & state.read_paths),
        compactions=outcome.compactions,
        tokenizer_id=runtime.tokenizer.tokenizer_id,
        session_id=runtime.session_id,
    )