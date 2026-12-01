"""Adapt a session record to a ``run_baseline`` execution."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from coding_harness.observability.logging import emit_trace_event
from coding_harness.runtime.loop import BaselineResult, run_baseline
from coding_harness.runtime.policy import PolicyDecision

from .completion import set_status_if_active
from .models import SessionStatus
from .records import SessionRecord

if TYPE_CHECKING:
    from .service import HarnessService


def execute(
    service: HarnessService, record: SessionRecord
) -> BaselineResult:
    spec = record.spec
    handler = spec.approval_handler
    if handler is None:
        if record.broker is None:
            raise RuntimeError("session has no approval broker")
        handler = record.broker.request
    else:
        handler = wrap_external_handler(service, record, handler)
    return run_baseline(
        spec.task,
        spec.workspace,
        spec.trace_dir,
        spec.model_config,
        spec.sandbox,
        run_id=spec.run_id,
        max_steps=spec.max_steps,
        context_window=spec.context_window,
        resume=spec.resume,
        harness_commit=spec.harness_commit,
        approval_mode=spec.approval_mode,
        approval_handler=handler,
        session_id_hint=record.info.session_id,
        cancel_event=record.cancel_event,
        stop_reason=lambda: record.stop_reason,
        event_sink=emit_trace_event if service._log_events else None,
        plan=spec.plan,
    )


def wrap_external_handler(
    service: HarnessService,
    record: SessionRecord,
    handler: Callable[[PolicyDecision, str, str, dict], bool],
) -> Callable[[PolicyDecision, str, str, dict], bool]:
    session_id = record.info.session_id

    def wrapped(
        decision: PolicyDecision,
        call_id: str,
        tool_name: str,
        args: dict,
    ) -> bool:
        set_status_if_active(
            service, session_id, SessionStatus.WAITING_APPROVAL
        )
        try:
            return bool(handler(decision, call_id, tool_name, args))
        finally:
            set_status_if_active(
                service, session_id, SessionStatus.RUNNING
            )

    return wrapped