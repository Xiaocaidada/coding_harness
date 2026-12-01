"""Finalize a session: status, trace ending, cleanup, answer file."""

from __future__ import annotations

import time
from pathlib import Path

from .session_setup import (
    SessionRuntime,
    requested_stop_reason,
    save_checkpoint,
    stop_answer,
    stop_requested,
)


def finalize(
    runtime: SessionRuntime,
    end_reason: str,
    answer: str,
    steps: int,
) -> tuple[str, str]:
    if end_reason != "completed" and stop_requested(runtime):
        end_reason = requested_stop_reason(runtime)
        answer = stop_answer(runtime)

    if end_reason == "completed":
        final_status = "completed"
    elif end_reason == "budget_exhausted":
        final_status = "budget_exhausted"
    elif end_reason in {"cancelled", "interrupted"}:
        final_status = end_reason
    else:
        final_status = "failed"

    save_checkpoint(runtime, final_status, steps)
    runtime.store.set_status(runtime.session_id, final_status)
    wall_ms = int((time.monotonic() - runtime.started) * 1000)
    turn_outcome = (
        "cancelled" if end_reason == "interrupted" else end_reason
    )
    runtime.recorder.turn_ended(
        turn_outcome,
        answer or None,
        turn=1,
        step=steps,
    )
    session_reason = (
        "user_cancelled"
        if end_reason == "cancelled"
        else "crash_recovered"
        if end_reason == "interrupted"
        else end_reason
        if end_reason in {"completed", "budget_exhausted", "error"}
        else "completed"
    )
    state = runtime.dispatch_state
    runtime.recorder.session_ended(
        session_reason,
        {
            "turns": 1,
            "steps": steps,
            "tool_calls": state.tool_calls,
            "tool_errors": state.tool_errors,
            "tokens_in": runtime.tokens_in,
            "tokens_out": runtime.tokens_out,
            "cost_usd": runtime.cost_usd,
            "wall_ms": wall_ms,
        },
    )
    runtime.recorder.close()
    runtime.store.close()
    runtime.sandbox.stop_session(runtime.container_id)
    return end_reason, answer


def write_answer(workspace: Path, answer: str) -> None:
    harness_dir = workspace / ".harness"
    harness_dir.mkdir(parents=True, exist_ok=True)
    (harness_dir / "answer.txt").write_text(
        answer, encoding="utf-8", newline="\n"
    )