"""In-process session service shared by the eval runner and the future daemon."""

from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path

from coding_harness.observability.logging import emit_trace_event
from coding_harness.observability.metrics import SessionMetrics, aggregate_events
from coding_harness.runtime.loop import BaselineResult, run_baseline
from coding_harness.runtime.policy import PolicyDecision
from coding_harness.runtime.state import CheckpointStore

from .approval import ApprovalBroker
from .layout import SessionLayout, write_json_atomic
from .layout import create as create_layout
from .models import (
    TERMINAL_STATUSES,
    SessionInfo,
    SessionSpec,
    SessionStatus,
)
from .registry import RegistryEntry, SessionRegistry, normalize_workspace
from .task_meta import snapshot_task
from .worker import SessionWorker

_SESSION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
_ACTIVE_STATUSES = frozenset(
    {
        SessionStatus.CREATED,
        SessionStatus.RUNNING,
        SessionStatus.WAITING_APPROVAL,
        SessionStatus.INTERRUPTED,
    }
)


class SessionRecoveryError(RuntimeError):
    pass


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_session_id() -> str:
    return (
        "s_"
        + datetime.now(UTC).strftime("%Y%m%d_%H%M%S_")
        + secrets.token_hex(2)
    )


def new_session_id() -> str:
    return _new_session_id()


def _meta_for(spec: SessionSpec, session_id: str) -> dict:
    model = spec.model_config
    return {
        "session_id": session_id,
        "task_id": spec.task.id,
        "run_id": spec.run_id,
        "workspace": str(spec.workspace),
        "trace_dir": str(spec.trace_dir),
        "model_config": {
            "base_url": model.base_url,
            "model": model.model,
            "temperature": model.temperature,
            "max_output_tokens": model.max_output_tokens,
            "seed": model.seed,
            "no_think": model.no_think,
            "provider": model.provider,
            "tool_mode": model.tool_mode,
            "request_interval": model.request_interval,
        },
        "max_steps": spec.max_steps,
        "context_window": spec.context_window,
        "approval_mode": spec.approval_mode,
        "harness_commit": spec.harness_commit,
        "created_at": _utc_now(),
        "task_snapshot": snapshot_task(spec.task),
    }


def _info_from_entry(entry: RegistryEntry) -> SessionInfo:
    return SessionInfo(
        session_id=entry.session_id,
        task_id=entry.task_id,
        status=SessionStatus(entry.status),
        started_at=entry.created_at,
        updated_at=entry.updated_at,
        last_error=entry.last_error,
        end_reason=entry.end_reason,
    )


@dataclass
class _SessionRecord:
    spec: SessionSpec
    info: SessionInfo
    layout: SessionLayout | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
    stop_reason: str = "cancelled"
    broker: ApprovalBroker | None = None
    worker: SessionWorker | None = None
    result: BaselineResult | None = None
    error: BaseException | None = None


@dataclass(frozen=True)
class TurnHandle:
    session_id: str
    turn_id: str
    _done: threading.Event
    _snapshot: Callable[[], SessionInfo]

    def wait(self, timeout: float | None = None) -> SessionInfo:
        self._done.wait(timeout)
        return self._snapshot()


class HarnessService:
    """Owns session lifecycle and durable registry state.

    Execution itself stays in ``run_baseline``. When ``state_root`` is provided
    sessions get ``state/sessions/<id>/`` (meta, traces, stats) and a row in
    ``state/registry.db``; otherwise the service uses an in-memory registry so
    the eval path stays artifact-free.
    """

    def __init__(
        self,
        state_root: Path | None = None,
        *,
        spec_loader: Callable[[RegistryEntry, dict], SessionSpec] | None = None,
        registry: SessionRegistry | None = None,
        log_events: bool = False,
    ) -> None:
        self.state_root = state_root.resolve() if state_root is not None else None
        if registry is not None:
            self.registry = registry
        elif self.state_root is not None:
            self.registry = SessionRegistry(self.state_root / "registry.db")
        else:
            self.registry = SessionRegistry(None)
        self._spec_loader = spec_loader
        self._log_events = log_events
        self._lock = threading.RLock()
        self._sessions: dict[str, _SessionRecord] = {}

    def create_session(
        self,
        spec: SessionSpec,
        *,
        prepare: Callable[[SessionLayout], None] | None = None,
    ) -> SessionInfo:
        session_id = self._resolve_session_id(spec)
        if session_id in {".", ".."} or not _SESSION_ID_PATTERN.fullmatch(
            session_id
        ):
            raise ValueError(f"invalid session id: {session_id}")
        layout = None
        layout_created = False
        if self.state_root is not None:
            root = self.state_root / "sessions" / session_id
            layout_created = not root.exists()
            try:
                layout = create_layout(self.state_root, session_id)
                if prepare is not None:
                    prepare(layout)
            except BaseException:
                if layout_created:
                    shutil.rmtree(root, ignore_errors=True)
                raise
            spec = replace(spec, trace_dir=layout.trace_dir)

        now = _utc_now()
        entry = RegistryEntry(
            session_id=session_id,
            task_id=spec.task.id,
            status=SessionStatus.CREATED.value,
            workspace_path=normalize_workspace(spec.workspace),
            trace_dir=str(spec.trace_dir),
            model=spec.model_config.model,
            created_at=now,
            updated_at=now,
            meta=_meta_for(spec, session_id),
        )
        with self._lock:
            if session_id in self._sessions:
                raise ValueError(f"session already exists: {session_id}")
            try:
                self.registry.create(entry)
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
            self._sessions[session_id] = _SessionRecord(
                spec=spec,
                info=info,
                layout=layout,
                broker=self._make_broker(spec, session_id),
            )
            return info

    def run_sync(self, spec: SessionSpec) -> BaselineResult:
        """Embedded mode: execute on the caller's thread through the same kernel."""
        info = self.create_session(spec)
        record = self._record_or_raise(info.session_id)
        self._begin(record)
        try:
            result = self._execute(record)
        except BaseException as exc:  # noqa: BLE001 - callers classify the failure
            self._finish_error(record, exc)
            raise
        self._finish_result(record, result)
        return result

    def start(self, session_id: str) -> TurnHandle:
        with self._lock:
            record = self._record_or_raise(session_id)
            if record.info.status is SessionStatus.INTERRUPTED:
                raise RuntimeError(
                    f"session is interrupted; use resume(): {session_id}"
                )
            if record.info.status in TERMINAL_STATUSES:
                raise RuntimeError(f"session is already finished: {session_id}")
            if record.worker is not None and record.worker.is_alive():
                raise RuntimeError(f"session is already running: {session_id}")
            self._begin(record)
            turn_id = self._start_worker(record)
            return TurnHandle(
                session_id=session_id,
                turn_id=turn_id,
                _done=record.done_event,
                _snapshot=lambda: self.get(session_id),
            )

    def resume(self, session_id: str) -> TurnHandle:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                entry = self.registry.get(session_id)
                if entry is None:
                    raise KeyError(f"unknown session: {session_id}")
                if entry.status != SessionStatus.INTERRUPTED.value:
                    raise RuntimeError(
                        f"session is not interrupted: {session_id}"
                    )
                if self._spec_loader is None:
                    raise SessionRecoveryError(
                        "no spec loader configured for restart recovery"
                    )
                spec = self._spec_loader(entry, entry.meta or {})
                spec = replace(spec, resume=True, session_id=session_id)
                layout = (
                    create_layout(self.state_root, session_id)
                    if self.state_root is not None
                    else None
                )
                record = _SessionRecord(
                    spec=spec,
                    info=_info_from_entry(entry),
                    layout=layout,
                )
                self._sessions[session_id] = record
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
            self._begin(record)
            turn_id = self._start_worker(record)
            return TurnHandle(
                session_id=session_id,
                turn_id=turn_id,
                _done=record.done_event,
                _snapshot=lambda: self.get(session_id),
            )

    def cancel(self, session_id: str) -> bool:
        return self._stop(session_id, SessionStatus.CANCELLED, "cancelled")

    def interrupt(self, session_id: str) -> bool:
        return self._stop(session_id, SessionStatus.INTERRUPTED, "interrupted")

    def shutdown(self, timeout: float = 10.0) -> None:
        with self._lock:
            ids = [
                session_id
                for session_id, record in self._sessions.items()
                if record.info.status in _ACTIVE_STATUSES
            ]
        for session_id in ids:
            self.interrupt(session_id)
        deadline = time.monotonic() + max(0.0, timeout)
        for session_id in ids:
            remaining = max(0.0, deadline - time.monotonic())
            self.wait(session_id, timeout=remaining)
        for session_id in ids:
            info = self.get(session_id)
            if info.status in _ACTIVE_STATUSES:
                self._mark_interrupted(session_id)

    def recover(self) -> list[SessionInfo]:
        """Call once at startup; running rows from a dead process become interrupted."""
        entries = self.registry.recover_running()
        with self._lock:
            for entry in entries:
                record = self._sessions.get(entry.session_id)
                if record is not None:
                    record.info = replace(
                        record.info,
                        status=SessionStatus.INTERRUPTED,
                        end_reason="interrupted",
                        updated_at=entry.updated_at,
                    )
        return [_info_from_entry(entry) for entry in entries]

    def resolve_approval(
        self, session_id: str, call_id: str, approved: bool
    ) -> bool:
        with self._lock:
            record = self._record_or_raise(session_id)
        if record.broker is None:
            return False
        return record.broker.resolve(call_id, approved)

    def pending_approvals(self, session_id: str) -> list[dict]:
        with self._lock:
            record = self._record_or_raise(session_id)
        if record.broker is None:
            return []
        return record.broker.pending()

    def get(self, session_id: str) -> SessionInfo:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is not None:
                return record.info
        entry = self.registry.get(session_id)
        if entry is None:
            raise KeyError(f"unknown session: {session_id}")
        return _info_from_entry(entry)

    def list_sessions(self) -> list[SessionInfo]:
        with self._lock:
            infos = {
                session_id: record.info
                for session_id, record in self._sessions.items()
            }
        for entry in self.registry.list():
            infos.setdefault(entry.session_id, _info_from_entry(entry))
        return sorted(
            infos.values(),
            key=lambda info: (info.started_at or "", info.session_id),
        )

    def wait(self, session_id: str, timeout: float | None = None) -> SessionInfo:
        with self._lock:
            record = self._sessions.get(session_id)
        if record is not None:
            record.done_event.wait(timeout)
        return self.get(session_id)

    def events(self, session_id: str, after_seq: int = 0) -> list[dict]:
        with self._lock:
            record = self._sessions.get(session_id)
            trace_dir = record.spec.trace_dir if record is not None else None
        if trace_dir is None:
            entry = self.registry.get(session_id)
            if entry is None:
                raise KeyError(f"unknown session: {session_id}")
            trace_dir = Path(entry.trace_dir)
        path = trace_dir / "events.jsonl"
        if not path.is_file():
            return []
        events: list[dict] = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if int(event.get("seq", 0)) <= after_seq:
                continue
            events.append(event)
        return events

    def session_metrics(self, session_id: str) -> dict:
        info = self.get(session_id)
        return aggregate_events(
            self.events(session_id),
            session_id=session_id,
            status=info.status.value,
        ).as_dict()

    def all_session_metrics(self) -> list[SessionMetrics]:
        return [
            aggregate_events(
                self.events(info.session_id),
                session_id=info.session_id,
                status=info.status.value,
            )
            for info in self.list_sessions()
        ]

    def stats(self, session_id: str) -> dict:
        with self._lock:
            record = self._sessions.get(session_id)
            info = record.info if record is not None else None
            result = record.result if record is not None else None
        if info is not None and result is not None:
            payload = self._stats_payload(info, result)
            payload["metrics"] = self.session_metrics(session_id)
            return payload
        entry = self.registry.get(session_id)
        if entry is None:
            raise KeyError(f"unknown session: {session_id}")
        stats: dict = {
            "session_id": entry.session_id,
            "task_id": entry.task_id,
            "status": entry.status,
            "end_reason": entry.end_reason,
        }
        if self.state_root is not None:
            path = self.state_root / "sessions" / session_id / "stats.json"
            if path.is_file():
                stats.update(
                    json.loads(path.read_text(encoding="utf-8"))
                )
        return stats

    def close(self) -> None:
        self.registry.close()

    def _stop(
        self,
        session_id: str,
        terminal_status: SessionStatus,
        end_reason: str,
    ) -> bool:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                entry = self.registry.get(session_id)
                if entry is None:
                    raise KeyError(f"unknown session: {session_id}")
                if entry.status in {
                    status.value for status in TERMINAL_STATUSES
                }:
                    return False
                self.registry.update(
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
                    updated_at=_utc_now(),
                )
                self.registry.update(
                    session_id,
                    status=terminal_status.value,
                    end_reason=end_reason,
                )
                record.done_event.set()
            if record.broker is not None:
                record.broker.cancel_all()
            return True

    def _mark_interrupted(self, session_id: str) -> None:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is not None and record.info.status not in TERMINAL_STATUSES:
                record.info = replace(
                    record.info,
                    status=SessionStatus.INTERRUPTED,
                    end_reason="interrupted",
                    updated_at=_utc_now(),
                )
            self.registry.update(
                session_id,
                status=SessionStatus.INTERRUPTED.value,
                end_reason="interrupted",
            )

    def _begin(self, record: _SessionRecord) -> None:
        with self._lock:
            record.stop_reason = "cancelled"
            record.cancel_event = threading.Event()
            record.done_event.clear()
            record.result = None
            record.error = None
            record.worker = None
            record.broker = self._make_broker(
                record.spec, record.info.session_id
            )
            record.info = replace(
                record.info,
                status=SessionStatus.RUNNING,
                end_reason=None,
                last_error=None,
                updated_at=_utc_now(),
            )
            self.registry.update(
                record.info.session_id,
                status=SessionStatus.RUNNING.value,
                clear_end_reason=True,
                clear_last_error=True,
            )

    def _start_worker(self, record: _SessionRecord) -> str:
        turn_id = f"t_{secrets.token_hex(4)}"
        record.info = replace(
            record.info,
            turn_id=turn_id,
            updated_at=_utc_now(),
        )
        worker = SessionWorker(
            runner=lambda: self._execute(record),
            on_done=lambda finished: self._finish(record, finished),
        )
        record.worker = worker
        worker.start()
        return turn_id

    def _execute(self, record: _SessionRecord) -> BaselineResult:
        spec = record.spec
        handler = spec.approval_handler
        if handler is None:
            if record.broker is None:
                raise RuntimeError("session has no approval broker")
            handler = record.broker.request
        else:
            handler = self._wrap_external_handler(record, handler)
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
            event_sink=emit_trace_event if self._log_events else None,
            plan=spec.plan,
        )

    def _wrap_external_handler(
        self,
        record: _SessionRecord,
        handler: Callable[[PolicyDecision, str, str, dict], bool],
    ) -> Callable[[PolicyDecision, str, str, dict], bool]:
        session_id = record.info.session_id

        def wrapped(
            decision: PolicyDecision,
            call_id: str,
            tool_name: str,
            args: dict,
        ) -> bool:
            self._set_status_if_active(session_id, SessionStatus.WAITING_APPROVAL)
            try:
                return bool(handler(decision, call_id, tool_name, args))
            finally:
                self._set_status_if_active(session_id, SessionStatus.RUNNING)

        return wrapped

    def _make_broker(
        self, spec: SessionSpec, session_id: str
    ) -> ApprovalBroker:
        return ApprovalBroker(
            timeout_s=spec.approval_timeout_s,
            on_status=lambda status: self._set_status_if_active(
                session_id, status
            ),
        )

    def _finish(self, record: _SessionRecord, worker: SessionWorker) -> None:
        if worker.error is not None:
            self._finish_error(record, worker.error)
        elif worker.result is not None:
            self._finish_result(record, worker.result)
        else:
            self._finish_error(
                record,
                RuntimeError("session worker ended without a result"),
            )

    def _finish_result(
        self, record: _SessionRecord, result: BaselineResult
    ) -> None:
        with self._lock:
            record.result = result
            status = self._status_for(result.end_reason)
            record.info = replace(
                record.info,
                status=status,
                step=result.steps,
                end_reason=result.end_reason,
                last_error=None,
                updated_at=_utc_now(),
            )
            self.registry.update(
                record.info.session_id,
                status=status.value,
                end_reason=result.end_reason,
                clear_last_error=True,
            )
            if record.layout is not None:
                payload = self._stats_payload(record.info, result)
                payload["metrics"] = self.session_metrics(
                    record.info.session_id
                )
                write_json_atomic(
                    record.layout.stats_path,
                    payload,
                )
            record.done_event.set()

    def _finish_error(
        self, record: _SessionRecord, error: BaseException
    ) -> None:
        message = str(error)[:2_000]
        with self._lock:
            record.error = error
            record.info = replace(
                record.info,
                status=SessionStatus.FAILED,
                end_reason="error",
                last_error=message,
                updated_at=_utc_now(),
            )
            self.registry.update(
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
                payload["metrics"] = self.session_metrics(
                    record.info.session_id
                )
                write_json_atomic(record.layout.stats_path, payload)
            record.done_event.set()

    def _set_status_if_active(
        self, session_id: str, status: SessionStatus
    ) -> None:
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                return
            if record.info.status in TERMINAL_STATUSES:
                return
            record.info = replace(
                record.info,
                status=status,
                updated_at=_utc_now(),
            )
            self.registry.update(session_id, status=status.value)

    def _status_for(self, end_reason: str) -> SessionStatus:
        if end_reason == "completed":
            return SessionStatus.COMPLETED
        if end_reason == "cancelled":
            return SessionStatus.CANCELLED
        if end_reason == "interrupted":
            return SessionStatus.INTERRUPTED
        return SessionStatus.FAILED

    def _resolve_session_id(self, spec: SessionSpec) -> str:
        resumed_id = self._load_resumed_session_id(spec) if spec.resume else None
        if spec.session_id and resumed_id and spec.session_id != resumed_id:
            raise ValueError(
                f"resume session mismatch: {spec.session_id} != {resumed_id}"
            )
        return spec.session_id or resumed_id or _new_session_id()

    @staticmethod
    def _load_resumed_session_id(spec: SessionSpec) -> str | None:
        store = CheckpointStore(spec.trace_dir / "session.db")
        try:
            loaded = store.load_latest()
            return loaded.state.session_id if loaded is not None else None
        finally:
            store.close()

    def _record_or_raise(self, session_id: str) -> _SessionRecord:
        record = self._sessions.get(session_id)
        if record is None:
            raise KeyError(f"unknown session: {session_id}")
        return record

    @staticmethod
    def _stats_payload(info: SessionInfo, result: BaselineResult) -> dict:
        return {
            "session_id": info.session_id,
            "task_id": info.task_id,
            "status": info.status.value,
            "step": info.step,
            "end_reason": info.end_reason,
            "answer": result.answer,
            "steps": result.steps,
            "tool_calls": result.tool_calls,
            "tool_errors": result.tool_errors,
            "duplicate_calls": result.duplicate_calls,
            "tokens_in": result.tokens_in,
            "tokens_out": result.tokens_out,
            "cost_usd": result.cost_usd,
            "pricing_version": result.pricing_version,
            "duration_ms": result.duration_ms,
            "retrieved_files": result.retrieved_files,
            "retrieval_hits": result.retrieval_hits,
            "compactions": result.compactions,
            "tokenizer_id": result.tokenizer_id,
            "trace_path": str(result.trace_path),
        }