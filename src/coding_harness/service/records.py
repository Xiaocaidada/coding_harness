"""Internal session records, handles, and metadata helpers."""

from __future__ import annotations

import re
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from coding_harness.runtime.loop import BaselineResult

from .approval import ApprovalBroker
from .layout import SessionLayout
from .models import SessionInfo, SessionSpec, SessionStatus
from .registry import RegistryEntry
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


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_session_id() -> str:
    return (
        "s_"
        + datetime.now(UTC).strftime("%Y%m%d_%H%M%S_")
        + secrets.token_hex(2)
    )


def meta_for(spec: SessionSpec, session_id: str) -> dict:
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
        "created_at": utc_now(),
        "task_snapshot": snapshot_task(spec.task),
    }


def info_from_entry(entry: RegistryEntry) -> SessionInfo:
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
class SessionRecord:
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