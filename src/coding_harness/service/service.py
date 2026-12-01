"""In-process session service shared by the eval runner and the future daemon.

The service owns process-local state (session records, locks, worker threads).
Behavior lives in focused modules:

- ``records``: session record, handle, and metadata helpers
- ``lifecycle``: creation, start, execution, and approval binding
- ``recovery``: startup recovery and resume
- ``control``: cancel, interrupt, and shutdown
- ``completion``: terminal state and stats persistence
- ``views``: read-only queries (info, events, metrics, stats)
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path

from coding_harness.observability.metrics import SessionMetrics
from coding_harness.runtime.loop import BaselineResult

from . import control, lifecycle, recovery, views
from .layout import SessionLayout
from .models import SessionInfo, SessionSpec
from .records import (
    SessionRecord,
    SessionRecoveryError,
    TurnHandle,
    new_session_id,
)
from .registry import RegistryEntry, SessionRegistry

__all__ = [
    "HarnessService",
    "SessionRecoveryError",
    "TurnHandle",
    "new_session_id",
]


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
        self._sessions: dict[str, SessionRecord] = {}

    def create_session(
        self,
        spec: SessionSpec,
        *,
        prepare: Callable[[SessionLayout], None] | None = None,
    ) -> SessionInfo:
        return lifecycle.create_session(self, spec, prepare=prepare)

    def run_sync(self, spec: SessionSpec) -> BaselineResult:
        """Embedded mode: execute on the caller's thread through the same kernel."""
        return lifecycle.run_sync(self, spec)

    def start(self, session_id: str) -> TurnHandle:
        return lifecycle.start(self, session_id)

    def resume(self, session_id: str) -> TurnHandle:
        return recovery.resume(self, session_id)

    def cancel(self, session_id: str) -> bool:
        return control.cancel(self, session_id)

    def interrupt(self, session_id: str) -> bool:
        return control.interrupt(self, session_id)

    def shutdown(self, timeout: float = 10.0) -> None:
        control.shutdown(self, timeout)

    def recover(self) -> list[SessionInfo]:
        """Call once at startup; running rows from a dead process become interrupted."""
        return recovery.recover(self)

    def resolve_approval(
        self, session_id: str, call_id: str, approved: bool
    ) -> bool:
        return lifecycle.resolve_approval(
            self, session_id, call_id, approved
        )

    def pending_approvals(self, session_id: str) -> list[dict]:
        return lifecycle.pending_approvals(self, session_id)

    def get(self, session_id: str) -> SessionInfo:
        return views.get(self, session_id)

    def list_sessions(self) -> list[SessionInfo]:
        return views.list_sessions(self)

    def wait(self, session_id: str, timeout: float | None = None) -> SessionInfo:
        return views.wait(self, session_id, timeout)

    def events(self, session_id: str, after_seq: int = 0) -> list[dict]:
        return views.events(self, session_id, after_seq)

    def session_metrics(self, session_id: str) -> dict:
        return views.session_metrics(self, session_id)

    def all_session_metrics(self) -> list[SessionMetrics]:
        return views.all_session_metrics(self)

    def stats(self, session_id: str) -> dict:
        return views.stats(self, session_id)

    def close(self) -> None:
        views.close(self)