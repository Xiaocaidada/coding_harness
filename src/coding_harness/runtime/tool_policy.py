"""Policy, duplicate, and approval outcomes for tool calls."""

from __future__ import annotations

import time
from collections.abc import Callable

from .policy import PolicyDecision
from .tool_state import DispatchState
from .trace import TraceRecorder


def skip_duplicate(
    *,
    recorder: TraceRecorder,
    state: DispatchState,
    history: list[dict],
    tool_results: list[dict],
    call_id: str,
    tool_name: str,
    step: int,
) -> None:
    state.duplicate_calls += 1
    state.tool_calls += 1
    message = (
        "Duplicate call skipped: "
        f"{tool_name} was already called with the same arguments. "
        "Choose a different action or return a final answer."
    )
    recorder.tool_completed(
        call_id,
        name=tool_name,
        status="error",
        exit_code=None,
        duration_ms=0,
        stdout=message,
        stderr="",
        truncated=False,
        turn=1,
        step=step,
    )
    history.append(
        {
            "role": "assistant",
            "content": f"duplicate {tool_name} call skipped",
        }
    )
    tool_results.append(
        {
            "call_id": call_id,
            "tool": tool_name,
            "content": message,
            "ok": False,
        }
    )


def record_denied(
    *,
    recorder: TraceRecorder,
    state: DispatchState,
    history: list[dict],
    tool_results: list[dict],
    call_id: str,
    tool_name: str,
    message: str,
    step: int,
) -> None:
    state.tool_calls += 1
    state.tool_errors += 1
    recorder.tool_completed(
        call_id,
        name=tool_name,
        status="error",
        exit_code=None,
        duration_ms=0,
        stdout=message,
        stderr="",
        truncated=False,
        turn=1,
        step=step,
    )
    history.append(
        {"role": "assistant", "content": f"policy denied {tool_name}"}
    )
    tool_results.append(
        {
            "call_id": call_id,
            "tool": tool_name,
            "content": message,
            "ok": False,
        }
    )


def approve(
    *,
    recorder: TraceRecorder,
    approval_handler: Callable[
        [PolicyDecision, str, str, dict], bool
    ]
    | None,
    policy_decision: PolicyDecision,
    call_id: str,
    tool_name: str,
    args: dict,
    step: int,
) -> bool:
    approval_id = f"ap_{step}_{call_id}"
    diff_blob = (
        recorder.blob(str(args.get("patch", "")))
        if tool_name == "apply_patch" and args.get("patch")
        else None
    )
    recorder.approval_requested(
        approval_id,
        call_id=call_id,
        risk_tier=policy_decision.risk_tier,
        summary=f"{tool_name}: {policy_decision.reason}",
        diff_blob=diff_blob,
        turn=1,
        step=step,
    )
    approval_started = time.monotonic()
    approved = (
        approval_handler(policy_decision, call_id, tool_name, args)
        if approval_handler is not None
        else False
    )
    recorder.approval_resolved(
        approval_id,
        decision="approved" if approved else "denied",
        latency_ms=int((time.monotonic() - approval_started) * 1000),
        turn=1,
        step=step,
    )
    return approved