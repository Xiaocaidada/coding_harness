"""Append-only trace writer for eval runs and the baseline agent.

The writer core lives in ``trace_writer``; event construction is split into
session/context/model events and tool/policy events.
"""

from __future__ import annotations

from .trace_events import SessionEvents
from .trace_tool_events import ToolEvents
from .trace_writer import TraceWriter

__all__ = ["TraceRecorder"]


class TraceRecorder(SessionEvents, ToolEvents, TraceWriter):
    pass