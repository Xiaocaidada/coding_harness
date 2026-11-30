"""Session service boundary for embedded eval and the future local daemon."""

from .models import SessionInfo, SessionSpec, SessionStatus
from .registry import RegistryEntry, SessionRegistry, WorkspaceLeasedError
from .service import (
    HarnessService,
    SessionRecoveryError,
    TurnHandle,
    new_session_id,
)

__all__ = [
    "HarnessService",
    "RegistryEntry",
    "SessionInfo",
    "SessionRecoveryError",
    "SessionRegistry",
    "SessionSpec",
    "SessionStatus",
    "TurnHandle",
    "WorkspaceLeasedError",
    "new_session_id",
]