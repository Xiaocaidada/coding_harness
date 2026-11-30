"""In-process session service shared by the eval runner and the future daemon."""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

from coding_harness.runtime.loop import BaselineResult, run_baseline
from coding_harness.runtime.policy import PolicyDecision
from coding_harness.runtime.state import CheckpointStore

from .approval import ApprovalBroker
from .models import (
    TERMINAL_STATUSES,
    SessionInfo,
    SessionSpec,
    SessionStatus,
)
from .worker import SessionWorker


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_session_id() -> str:
    return (
        "s_"
        + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_")
        + secrets.token_hex(2)
    )


@dataclass
class _SessionRecord:
    spec: SessionSpec
    info: SessionInfo
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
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
    """Owns session lifecycle; execution itself stays in ``run_baseline``."""

    def __init__(self) -> None:
        self._sessions: dict[str, _SessionRecord] = {}
        self._lock = threading.RLock()

    def create_session(self, spec: SessionSpec) -> SessionInfo:
        session_id = self._resolve_session_id(spec)
        with self._lock:
            if session_id in self._sessions:
                raise ValueError(f"session already exists: {session_id}")
            now = _utc_now()
            info = SessionInfo(
                session_id=session_id,
                task_id=spec.task.id,
                status=SessionStatus.CREATED,
                started_at=now,
                updated_at=now,
            )
            broker = ApprovalBroker(
                timeout_s=spec.approval_timeout_s,
                on_status=lambda status: self._set_status_if_active(
                    session_id, status
                ),
            )
            self._sessions[session_id] = _SessionRecord(
                spec=spec,
                info=info,
                broker=broker,
            )
            return info

    def run_sync(self, spec: SessionSpec) -> BaselineResult:
        """Embedded mode: execute on the caller's thread through the same kernel."""
        info = self.create_session(spec)
        record = self._require(info.session_id)
        with self._lock:
            record.info = replace(
                record.info,
                status=SessionStatus.RUNNING,
                updated_at=_utc_now(),
            )
        try:
            result = self._execute(record)
        except BaseException as exc:  # noqa: BLE001 - callers classify the failure
            self._finish_error(record, exc)
            raise
        self._finish_result(record, result)
        return result

    def start(self, session_id: str) -> TurnHandle:
        with self._lock:
            record = self._require(session_id)
            if record.worker is not None and record.worker.is_alive():
                raise RuntimeError(f"session is already running: {session_id}")
            if record.info.status in TERMINAL_STATUSES:
                raise RuntimeError(f"session is already finished: {session_id}")
            turn_id = f"t_{secrets.token_hex(4)}"
            record.info = replace(
                record.info,
                status=SessionStatus.RUNNING,
                turn_id=turn_id,
                updated_at=_utc_now(),
            )
            record.done_event.clear()
            worker = SessionWorker(
                runner=lambda: self._execute(record),
                on_done=lambda finished: self._finish(record, finished),
            )
            record.worker = worker
            worker.start()
            return TurnHandle(
                session_id=session_id,
                turn_id=turn_id,
                _done=record.done_event,
                _snapshot=lambda: self.get(session_id),
            )

    def cancel(self, session_id: str) -> bool:
        with self._lock:
            record = self._require(session_id)
            if record.info.status in TERMINAL_STATUSES:
                return False
            record.cancel_event.set()
            if record.info.status is SessionStatus.CREATED:
                record.info = replace(
                    record.info,
                    status=SessionStatus.CANCELLED,
                    end_reason="cancelled",
                    updated_at=_utc_now(),
                )
                record.done_event.set()
        if record.broker is not None:
            record.broker.cancel_all()
        return True

    def resolve_approval(
        self, session_id: str, call_id: str, approved: bool
    ) -> bool:
        with self._lock:
            record = self._require(session_id)
        if record.broker is None:
            return False
        return record.broker.resolve(call_id, approved)

    def pending_approvals(self, session_id: str) -> list[dict]:
        with self._lock:
            record = self._require(session_id)
        if record.broker is None:
            return []
        return record.broker.pending()

    def get(self, session_id: str) -> SessionInfo:
        with self._lock:
            return self._require(session_id).info

    def list_sessions(self) -> list[SessionInfo]:
        with self._lock:
            return sorted(
                (record.info for record in self._sessions.values()),
                key=lambda info: (info.started_at or "", info.session_id),
            )

    def wait(self, session_id: str, timeout: float | None = None) -> SessionInfo:
        with self._lock:
            record = self._require(session_id)
        record.done_event.wait(timeout)
        return self.get(session_id)

    def events(self, session_id: str, after_seq: int = 0) -> list[dict]:
        with self._lock:
            record = self._require(session_id)
        path = record.spec.trace_dir / "events.jsonl"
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

    def stats(self, session_id: str) -> dict:
        with self._lock:
            record = self._require(session_id)
            info = record.info
            result = record.result
        stats: dict = {
            "session_id": info.session_id,
            "task_id": info.task_id,
            "status": info.status.value,
            "step": info.step,
            "end_reason": info.end_reason,
        }
        if result is None:
            return stats
        stats.update(
            {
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
        )
        return stats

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
            record.info = replace(
                record.info,
                status=self._status_for(result.end_reason),
                step=result.steps,
                end_reason=result.end_reason,
                last_error=None,
                updated_at=_utc_now(),
            )
            record.done_event.set()

    def _finish_error(
        self, record: _SessionRecord, error: BaseException
    ) -> None:
        with self._lock:
            record.error = error
            record.info = replace(
                record.info,
                status=SessionStatus.FAILED,
                end_reason="error",
                last_error=str(error)[:2_000],
                updated_at=_utc_now(),
            )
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

    def _require(self, session_id: str) -> _SessionRecord:
        record = self._sessions.get(session_id)
        if record is None:
            raise KeyError(f"unknown session: {session_id}")
        return record

    @staticmethod
    def _status_for(end_reason: str) -> SessionStatus:
        if end_reason == "completed":
            return SessionStatus.COMPLETED
        if end_reason == "cancelled":
            return SessionStatus.CANCELLED
        return SessionStatus.FAILED