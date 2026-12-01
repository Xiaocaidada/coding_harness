"""Value objects for the session service boundary."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from coding_harness.eval.models import Task
from coding_harness.eval.sandbox import DockerSandbox
from coding_harness.runtime.model import ModelConfig
from coding_harness.runtime.policy import PolicyDecision


class SessionStatus(StrEnum):
    CREATED = "created"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset(
    {SessionStatus.COMPLETED, SessionStatus.FAILED, SessionStatus.CANCELLED}
)


@dataclass(frozen=True)
class SessionSpec:
    """Everything needed to execute one baseline session."""

    task: Task
    workspace: Path
    trace_dir: Path
    model_config: ModelConfig
    sandbox: DockerSandbox
    run_id: str = ""
    max_steps: int | None = None
    context_window: int = 32_768
    resume: bool = False
    harness_commit: str = "uncommitted"
    approval_mode: str = "full_auto"
    approval_timeout_s: float = 300.0
    approval_handler: Callable[[PolicyDecision, str, str, dict], bool] | None = None
    session_id: str | None = None
    plan: str | None = None


@dataclass(frozen=True)
class SessionInfo:
    """A point-in-time view of a session; never contains model output."""

    session_id: str
    task_id: str
    status: SessionStatus
    step: int = 0
    started_at: str | None = None
    updated_at: str | None = None
    last_error: str | None = None
    end_reason: str | None = None
    turn_id: str | None = None