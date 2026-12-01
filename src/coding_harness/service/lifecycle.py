"""Session creation, start, execution, and approval binding."""

from __future__ import annotations

import secrets
import shutil
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from coding_harness.runtime.loop import BaselineResult
from coding_harness.runtime.state import CheckpointStore

from .approval import ApprovalBroker
from .completion import finish, finish_error, finish_result, set_status_if_active
from .execution import execute
from .layout import SessionLayout, write_json_atomic
from .layout import create as create_layout
from .models import (
    TERMINAL_STATUSES,
    SessionInfo,
    SessionSpec,
    SessionStatus,
)
from .records import (
    _SESSION_ID_PATTERN,
    SessionRecord,
    TurnHandle,
    meta_for,
    new_session_id,
    utc_now,
)
from .registry import RegistryEntry, normalize_workspace
from .worker import SessionWorker

if TYPE_CHECKING:
    from .service import HarnessService


def create_session(
    service: HarnessService,
    spec: SessionSpec,
    *,
    prepare: Callable[[SessionLayout], None] | None = None,
) -> SessionInfo:
    session_id = resolve_session_id(service, spec)
    if session_id in {".", ".."} or not _SESSION_ID_PATTERN.fullmatch(
        session_id
    ):
        raise ValueError(f"invalid session id: {session_id}")
    layout = None
    layout_created = False
    if service.state_root is not None:
        root = service.state_root / "sessions" / session_id
        layout_created = not root.exists()
        try:
            layout = create_layout(service.state_root, session_id)
            if prepare is not None:
                prepare(layout)
        except BaseException:
            if layout_created:
                shutil.rmtree(root, ignore_errors=True)
            raise
        spec = replace(spec, trace_dir=layout.trace_dir)

    now = utc_now()
    entry = RegistryEntry(
        session_id=session_id,
        task_id=spec.task.id,
        status=SessionStatus.CREATED.value,
        workspace_path=normalize_workspace(spec.workspace),
        trace_dir=str(spec.trace_dir),
        model=spec.model_config.model,
        created_at=now,
        updated_at=now,
        meta=meta_for(spec, session_id),
    )
    with service._lock:
        if session_id in service._sessions:
            raise ValueError(f"session already exists: {session_id}")
        try:
            service.registry.create(entry)
            if layout is not None:
                write_json_atomic(layout.meta_path, entry.meta or {})
        except BaseException:
            if layout is not None and layout_created:
                shutil.rmtree(layout.root, ignore_errors=True)
            raise
        info = SessionInfo(
            session_id=session_id,
            task_id=spec.task.id,
            status=SessionStatus.CREATED,
            started_at=now,
            updated_at=now,
        )
        service._sessions[session_id] = SessionRecord(
            spec=spec,
            info=info,
            layout=layout,
            broker=make_broker(service, spec, session_id),
        )
        return info


def run_sync(
    service: HarnessService, spec: SessionSpec
) -> BaselineResult:
    info = create_session(service, spec)
    record = record_or_raise(service, info.session_id)
    begin(service, record)
    try:
        result = execute(service, record)
    except BaseException as exc:
        finish_error(service, record, exc)
        raise
    finish_result(service, record, result)
    return result


def start(service: HarnessService, session_id: str) -> TurnHandle:
    with service._lock:
        record = record_or_raise(service, session_id)
        if record.info.status is SessionStatus.INTERRUPTED:
            raise RuntimeError(
                f"session is interrupted; use resume(): {session_id}"
            )
        if record.info.status in TERMINAL_STATUSES:
            raise RuntimeError(
                f"session is already finished: {session_id}"
            )
        if record.worker is not None and record.worker.is_alive():
            raise RuntimeError(f"session is already running: {session_id}")
        begin(service, record)
        turn_id = start_worker(service, record)
        return TurnHandle(
            session_id=session_id,
            turn_id=turn_id,
            _done=record.done_event,
            _snapshot=lambda: service.get(session_id),
        )


def begin(service: HarnessService, record: SessionRecord) -> None:
    with service._lock:
        record.stop_reason = "cancelled"
        record.cancel_event = threading.Event()
        record.done_event.clear()
        record.result = None
        record.error = None
        record.worker = None
        record.broker = make_broker(
            service, record.spec, record.info.session_id
        )
        record.info = replace(
            record.info,
            status=SessionStatus.RUNNING,
            end_reason=None,
            last_error=None,
            updated_at=utc_now(),
        )
        service.registry.update(
            record.info.session_id,
            status=SessionStatus.RUNNING.value,
            clear_end_reason=True,
            clear_last_error=True,
        )


def start_worker(service: HarnessService, record: SessionRecord) -> str:
    turn_id = f"t_{secrets.token_hex(4)}"
    record.info = replace(
        record.info,
        turn_id=turn_id,
        updated_at=utc_now(),
    )
    worker = SessionWorker(
        runner=lambda: execute(service, record),
        on_done=lambda finished: finish(service, record, finished),
    )
    record.worker = worker
    worker.start()
    return turn_id


def make_broker(
    service: HarnessService, spec: SessionSpec, session_id: str
) -> ApprovalBroker:
    return ApprovalBroker(
        timeout_s=spec.approval_timeout_s,
        on_status=lambda status: set_status_if_active(
            service, session_id, status
        ),
    )


def resolve_approval(
    service: HarnessService,
    session_id: str,
    call_id: str,
    approved: bool,
) -> bool:
    with service._lock:
        record = record_or_raise(service, session_id)
    if record.broker is None:
        return False
    return record.broker.resolve(call_id, approved)


def pending_approvals(
    service: HarnessService, session_id: str
) -> list[dict]:
    with service._lock:
        record = record_or_raise(service, session_id)
    if record.broker is None:
        return []
    return record.broker.pending()


def record_or_raise(
    service: HarnessService, session_id: str
) -> SessionRecord:
    record = service._sessions.get(session_id)
    if record is None:
        raise KeyError(f"unknown session: {session_id}")
    return record


def resolve_session_id(
    service: HarnessService, spec: SessionSpec
) -> str:
    resumed_id = (
        load_resumed_session_id(spec) if spec.resume else None
    )
    if spec.session_id and resumed_id and spec.session_id != resumed_id:
        raise ValueError(
            f"resume session mismatch: {spec.session_id} != {resumed_id}"
        )
    return spec.session_id or resumed_id or new_session_id()


def load_resumed_session_id(spec: SessionSpec) -> str | None:
    store = CheckpointStore(spec.trace_dir / "session.db")
    try:
        loaded = store.load_latest()
        return loaded.state.session_id if loaded is not None else None
    finally:
        store.close()