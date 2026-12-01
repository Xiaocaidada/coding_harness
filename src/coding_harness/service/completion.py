"""Finish sessions and persist their terminal state."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from coding_harness.runtime.loop import BaselineResult

from .layout import write_json_atomic
from .models import TERMINAL_STATUSES, SessionStatus
from .records import SessionRecord, utc_now
from .views import session_metrics, stats_payload
from .worker import SessionWorker

if TYPE_CHECKING:
    from .service import HarnessService


def finish(
    service: HarnessService,
    record: SessionRecord,
    worker: SessionWorker,
) -> None:
    if worker.error is not None:
        finish_error(service, record, worker.error)
    elif worker.result is not None:
        finish_result(service, record, worker.result)
    else:
        finish_error(
            service,
            record,
            RuntimeError("session worker ended without a result"),
        )


def finish_result(
    service: HarnessService,
    record: SessionRecord,
    result: BaselineResult,
) -> None:
    with service._lock:
        record.result = result
        status = status_for(result.end_reason)
        record.info = replace(
            record.info,
            status=status,
            step=result.steps,
            end_reason=result.end_reason,
            last_error=None,
            updated_at=utc_now(),
        )
        service.registry.update(
            record.info.session_id,
            status=status.value,
            end_reason=result.end_reason,
            clear_last_error=True,
        )
        if record.layout is not None:
            payload = stats_payload(record.info, result)
            payload["metrics"] = session_metrics(
                service, record.info.session_id
            )
            write_json_atomic(record.layout.stats_path, payload)
        record.done_event.set()


def finish_error(
    service: HarnessService,
    record: SessionRecord,
    error: BaseException,
) -> None:
    message = str(error)[:2_000]
    with service._lock:
        record.error = error
        record.info = replace(
            record.info,
            status=SessionStatus.FAILED,
            end_reason="error",
            last_error=message,
            updated_at=utc_now(),
        )
        service.registry.update(
            record.info.session_id,
            status=SessionStatus.FAILED.value,
            end_reason="error",
            last_error=message,
        )
        if record.layout is not None:
            payload: dict = {
                "session_id": record.info.session_id,
                "task_id": record.info.task_id,
                "status": SessionStatus.FAILED.value,
                "end_reason": "error",
                "error": message,
            }
            payload["metrics"] = session_metrics(
                service, record.info.session_id
            )
            write_json_atomic(record.layout.stats_path, payload)
        record.done_event.set()


def set_status_if_active(
    service: HarnessService,
    session_id: str,
    status: SessionStatus,
) -> None:
    with service._lock:
        record = service._sessions.get(session_id)
        if record is None:
            return
        if record.info.status in TERMINAL_STATUSES:
            return
        record.info = replace(
            record.info,
            status=status,
            updated_at=utc_now(),
        )
        service.registry.update(session_id, status=status.value)


def status_for(end_reason: str) -> SessionStatus:
    if end_reason == "completed":
        return SessionStatus.COMPLETED
    if end_reason == "cancelled":
        return SessionStatus.CANCELLED
    if end_reason == "interrupted":
        return SessionStatus.INTERRUPTED
    return SessionStatus.FAILED


def mark_interrupted(service: HarnessService, session_id: str) -> None:
    with service._lock:
        record = service._sessions.get(session_id)
        if (
            record is not None
            and record.info.status not in TERMINAL_STATUSES
        ):
            record.info = replace(
                record.info,
                status=SessionStatus.INTERRUPTED,
                end_reason="interrupted",
                updated_at=utc_now(),
            )
        service.registry.update(
            session_id,
            status=SessionStatus.INTERRUPTED.value,
            end_reason="interrupted",
        )