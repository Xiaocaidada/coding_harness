"""Mutable counters shared by tool dispatch helpers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class DispatchState:
    tool_calls: int = 0
    tool_errors: int = 0
    duplicate_calls: int = 0
    truncated_results: int = 0
    tool_result_total: int = 0
    retrieved_files: set[str] = field(default_factory=set)
    read_paths: set[str] = field(default_factory=set)
    applied_patches: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class DispatchOutcome:
    stopped: bool
    reason: str = ""
    answer: str = ""