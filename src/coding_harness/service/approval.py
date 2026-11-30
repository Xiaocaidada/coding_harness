"""Thread-safe approval broker for ask-mode tool calls."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from coding_harness.runtime.policy import PolicyDecision

from .models import SessionStatus


@dataclass
class _PendingApproval:
    call_id: str
    tool_name: str
    args: dict
    risk_tier: str
    requested_at: float
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False
    resolved: bool = False


class ApprovalBroker:
    """Blocks a session worker until a client resolves or the timeout expires."""

    def __init__(
        self,
        *,
        timeout_s: float = 300.0,
        on_status: Callable[[SessionStatus], None] | None = None,
    ) -> None:
        self._timeout_s = max(0.0, timeout_s)
        self._on_status = on_status
        self._lock = threading.Lock()
        self._pending: dict[str, _PendingApproval] = {}
        self._closed = False

    def request(
        self,
        decision: PolicyDecision,
        call_id: str,
        tool_name: str,
        args: dict,
    ) -> bool:
        pending = _PendingApproval(
            call_id=call_id,
            tool_name=tool_name,
            args=dict(args),
            risk_tier=decision.risk_tier,
            requested_at=time.monotonic(),
        )
        with self._lock:
            if self._closed:
                return False
            self._pending[call_id] = pending

        self._notify(SessionStatus.WAITING_APPROVAL)
        try:
            decided = pending.event.wait(self._timeout_s)
        finally:
            with self._lock:
                self._pending.pop(call_id, None)
            self._notify(SessionStatus.RUNNING)
        return bool(decided and pending.approved)

    def resolve(self, call_id: str, approved: bool) -> bool:
        with self._lock:
            pending = self._pending.get(call_id)
            if pending is None or pending.resolved:
                return False
            pending.approved = approved
            pending.resolved = True
        pending.event.set()
        return True

    def pending(self) -> list[dict]:
        with self._lock:
            return [
                {
                    "call_id": item.call_id,
                    "tool": item.tool_name,
                    "risk_tier": item.risk_tier,
                    "args": dict(item.args),
                    "requested_at_ms": int(item.requested_at * 1000),
                }
                for item in self._pending.values()
            ]

    def cancel_all(self) -> None:
        with self._lock:
            self._closed = True
            pending = list(self._pending.values())
        for item in pending:
            item.approved = False
            item.resolved = True
            item.event.set()

    def _notify(self, status: SessionStatus) -> None:
        if self._on_status is not None:
            self._on_status(status)