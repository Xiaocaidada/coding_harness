"""Startup recovery and resume of interrupted sessions."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .layout import create as create_layout
from .lifecycle import begin, start_worker
from .models import SessionInfo, SessionStatus
from .records import (
    SessionRecord,
    SessionRecoveryError,
    TurnHandle,
    info_from_entry,
)

if TYPE_CHECKING:
    from .service import HarnessService


def recover(service: HarnessService) -> list[SessionInfo]:
    """Call once at startup; running rows from a dead process become interrupted."""
    entries = service.registry.recover_running()
    with service._lock:
        for entry in entries:
            record = service._sessions.get(entry.session_id)
            if record is not None:
                record.info = replace(
                    record.info,
                    status=SessionStatus.INTERRUPTED,
                    end_reason="interrupted",
                    updated_at=entry.updated_at,
                )
    return [info_from_entry(entry) for entry in entries]


def resume(service: HarnessService, session_id: str) -> TurnHandle:
    with service._lock:
        record = service._sessions.get(session_id)
        if record is None:
            entry = service.registry.get(session_id)
            if entry is None:
                raise KeyError(f"unknown session: {session_id}")
            if entry.status != SessionStatus.INTERRUPTED.value:
                raise RuntimeError(
                    f"session is not interrupted: {session_id}"
                )
            if service._spec_loader is None:
                raise SessionRecoveryError(
                    "no spec loader configured for restart recovery"
                )
            spec = service._spec_loader(entry, entry.meta or {})
            spec = replace(spec, resume=True, session_id=session_id)
            layout = (
                create_layout(service.state_root, session_id)
                if service.state_root is not None
                else None
            )
            record = SessionRecord(
                spec=spec,
                info=info_from_entry(entry),
                layout=layout,
            )
            service._sessions[session_id] = record
        else:
            if record.info.status is not SessionStatus.INTERRUPTED:
                raise RuntimeError(
                    f"session is not interrupted: {session_id}"
                )
            if record.worker is not None and record.worker.is_alive():
                raise RuntimeError(
                    f"session worker is still running: {session_id}"
                )
            record.spec = replace(record.spec, resume=True)
        begin(service, record)
        turn_id = start_worker(service, record)
        return TurnHandle(
            session_id=session_id,
            turn_id=turn_id,
            _done=record.done_event,
            _snapshot=lambda: service.get(session_id),
        )