"""Session preparation: resume state, trace, container, tools, and budgets."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from coding_harness.eval.models import Task
from coding_harness.eval.sandbox import DockerSandbox

from .actions import _sha
from .guard import NoProgressGuard
from .model import ChatClient, ModelConfig
from .policy import PolicyDecision, PolicyEngine
from .prompts import TOOL_SPECS
from .retrieval import RepoIndex
from .session_resume import load_session
from .state import CheckpointStore, LoadedCheckpoint, SessionState
from .tokenizer import Tokenizer, tokenizer_for
from .tool_state import DispatchState
from .tools import TOOL_SCHEMAS
from .trace import TraceRecorder


@dataclass
class SessionRuntime:
    task: Task
    workspace: Path
    sandbox: DockerSandbox
    model_config: ModelConfig
    run_id: str
    context_window: int
    harness_commit: str
    approval_mode: str
    approval_handler: Callable[[PolicyDecision, str, str, dict], bool] | None
    stop_reason: str | Callable[[], str]
    plan: str | None
    session_id: str
    history: list[dict]
    tool_results: list[dict]
    parent: dict | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    pricing_version: str
    guard: NoProgressGuard
    repo_map: str
    base_wall_ms: int
    start_step: int
    store: CheckpointStore
    repo_index: RepoIndex
    recorder: TraceRecorder
    container_id: str
    tools: object
    client: ChatClient
    tokenizer: Tokenizer
    policy: PolicyEngine
    tool_text: str
    native_tools: list[dict]
    branch: str
    commit: str
    step_limit: int
    dispatch_state: DispatchState
    params: dict
    wall_deadline: float
    started: float
    cancel_event: threading.Event | None
    loaded: LoadedCheckpoint | None
    resumed: bool


def stop_requested(runtime: SessionRuntime) -> bool:
    return (
        runtime.cancel_event is not None
        and runtime.cancel_event.is_set()
    )


def requested_stop_reason(runtime: SessionRuntime) -> str:
    return (
        runtime.stop_reason()
        if callable(runtime.stop_reason)
        else runtime.stop_reason
    )


def stop_answer(runtime: SessionRuntime) -> str:
    if requested_stop_reason(runtime) == "interrupted":
        return "interrupted by shutdown"
    return "cancelled by user"


def save_checkpoint(
    runtime: SessionRuntime, status: str, at_step: int
) -> None:
    snapshot = SessionState(
        session_id=runtime.session_id,
        task_id=runtime.task.id,
        run_id=runtime.run_id,
        step=at_step,
        history=runtime.history,
        tool_results=runtime.tool_results,
        parent_envelope=runtime.parent,
        tokens_in=runtime.tokens_in,
        tokens_out=runtime.tokens_out,
        cost_usd=runtime.cost_usd,
        guard_state=runtime.guard.to_dict(),
        applied_patches=tuple(
            sorted(runtime.dispatch_state.applied_patches)
        ),
        repo_map=runtime.repo_map,
        container_id=runtime.container_id,
        status=status,
        last_seq=runtime.recorder.seq,
        pricing_version=runtime.pricing_version,
        wall_ms=runtime.base_wall_ms
        + int((time.monotonic() - runtime.started) * 1000),
    )
    checkpoint_id = runtime.store.save_checkpoint(snapshot)
    runtime.recorder.checkpoint_saved(
        checkpoint_id,
        snapshot.to_json(),
        at_seq=runtime.recorder.seq,
        step=at_step,
    )


def prepare_session(
    *,
    task: Task,
    workspace: Path,
    trace_dir: Path,
    model_config: ModelConfig,
    sandbox: DockerSandbox,
    run_id: str,
    max_steps: int | None,
    context_window: int,
    resume: bool,
    harness_commit: str,
    approval_mode: str,
    approval_handler: Callable[
        [PolicyDecision, str, str, dict], bool
    ]
    | None,
    session_id_hint: str | None,
    cancel_event: threading.Event | None,
    stop_reason: str | Callable[[], str],
    event_sink: Callable[[dict], None] | None,
    plan: str | None,
    client_factory,
    tools_factory,
    git_info,
    snapshot,
) -> SessionRuntime:
    started = time.monotonic()
    store = CheckpointStore(trace_dir / "session.db")
    repo_index = RepoIndex(workspace)
    data = load_session(
        store=store,
        repo_index=repo_index,
        resume=resume,
        session_id_hint=session_id_hint,
    )
    recorder = TraceRecorder(
        trace_dir,
        data.session_id,
        append=data.resumed,
        on_event=event_sink,
    )
    if data.previous_container:
        sandbox.stop_session(data.previous_container)
    container_id = sandbox.start_session(
        image=task.image, workspace=workspace
    )
    tools = tools_factory(workspace, sandbox, container_id)
    client = client_factory(model_config)
    tokenizer = tokenizer_for(model_config.model, model_config.provider)
    tool_risks = (
        tools.risk_map() if hasattr(tools, "risk_map") else None
    )
    policy = PolicyEngine(
        allowed_paths=task.grading.allowed_paths,
        forbidden_paths=task.grading.forbidden_paths,
        mode=approval_mode,
        tool_risks=tool_risks,
    )
    tool_text = (
        tools.prompt_text()
        if hasattr(tools, "prompt_text")
        else TOOL_SPECS
    )
    native_tools = (
        tools.schemas() if hasattr(tools, "schemas") else TOOL_SCHEMAS
    )
    branch, commit = git_info(workspace)
    step_limit = max_steps or task.budget.max_steps
    params = {
        "temperature": model_config.temperature,
        "max_tokens": model_config.max_output_tokens,
        "seed": model_config.seed,
        "tools_sha": _sha(tool_text),
    }
    remaining_wall_seconds = max(
        0.0, task.budget.wall_seconds - data.base_wall_ms / 1000
    )
    wall_deadline = started + remaining_wall_seconds
    return SessionRuntime(
        task=task,
        workspace=workspace,
        sandbox=sandbox,
        model_config=model_config,
        run_id=run_id,
        context_window=context_window,
        harness_commit=harness_commit,
        approval_mode=approval_mode,
        approval_handler=approval_handler,
        stop_reason=stop_reason,
        plan=plan,
        session_id=data.session_id,
        history=data.history,
        tool_results=data.tool_results,
        parent=data.parent,
        tokens_in=data.tokens_in,
        tokens_out=data.tokens_out,
        cost_usd=data.cost_usd,
        pricing_version=data.pricing_version,
        guard=data.guard,
        repo_map=data.repo_map,
        base_wall_ms=data.base_wall_ms,
        start_step=data.start_step,
        store=store,
        repo_index=repo_index,
        recorder=recorder,
        container_id=container_id,
        tools=tools,
        client=client,
        tokenizer=tokenizer,
        policy=policy,
        tool_text=tool_text,
        native_tools=native_tools,
        branch=branch,
        commit=commit,
        step_limit=step_limit,
        dispatch_state=DispatchState(
            applied_patches=data.applied_patches
        ),
        params=params,
        wall_deadline=wall_deadline,
        started=started,
        cancel_event=cancel_event,
        loaded=data.loaded,
        resumed=data.resumed,
    )


