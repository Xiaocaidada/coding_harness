"""Cancel, interrupt, and shutdown sessions."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import TYPE_CHECKING

from .completion import mark_interrupted
from .models import TERMINAL_STATUSES, SessionStatus
from .records import _ACTIVE_STATUSES, utc_now

if TYPE_CHECKING:
    from .service import HarnessService


def cancel(service: HarnessService, session_id: str) -> bool:
    return stop(service, session_id, SessionStatus.CANCELLED, "cancelled")


def interrupt(service: HarnessService, session_id: str) -> bool:
    return stop(service, session_id, SessionStatus.INTERRUPTED, "interrupted")


def shutdown(service: HarnessService, timeout: float = 10.0) -> None:
    with service._lock:
        ids = [
            session_id
            for session_id, record in service._sessions.items()
            if record.info.status in _ACTIVE_STATUSES
        ]
    for session_id in ids:
        interrupt(service, session_id)
    deadline = time.monotonic() + max(0.0, timeout)
    for session_id in ids:
        remaining = max(0.0, deadline - time.monotonic())
        service.wait(session_id, timeout=remaining)
    for session_id in ids:
        info = service.get(session_id)
        if info.status in _ACTIVE_STATUSES:
            mark_interrupted(service, session_id)


def stop(
    service: HarnessService,
    session_id: str,
    terminal_status: SessionStatus,
    end_reason: str,
) -> bool:
    with service._lock:
        record = service._sessions.get(session_id)
        if record is None:
            entry = service.registry.get(session_id)
            if entry is None:
                raise KeyError(f"unknown session: {session_id}")
            if entry.status in {
                status.value for status in TERMINAL_STATUSES
            }:
                return False
            service.registry.update(
                session_id,
                status=terminal_status.value,
                end_reason=end_reason,
            )
            return True
        if record.info.status in TERMINAL_STATUSES:
            return False
        record.stop_reason = end_reason
        record.cancel_event.set()
        if record.info.status in {
            SessionStatus.CREATED,
            SessionStatus.INTERRUPTED,
        }:
            record.info = replace(
                record.info,
                status=terminal_status,
                end_reason=end_reason,
                updated_at=utc_now(),
            )
            service.registry.update(
                session_id,
                status=terminal_status.value,
                end_reason=end_reason,
            )
            record.done_event.set()
        if record.broker is not None:
            record.broker.cancel_all()
        return True