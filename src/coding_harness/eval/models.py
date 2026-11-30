"""Typed evaluation objects shared across the instrument."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class Outcome(StrEnum):
    RESOLVED = "resolved"
    FAILED_TESTS = "failed_tests"
    PATCH_INVALID = "patch_invalid"
    TAMPERED = "tampered"
    BUDGET_EXHAUSTED = "budget_exhausted"
    INFRA_ERROR = "infra_error"
    CANCELLED = "cancelled"

    @property
    def counts_as_failure(self) -> bool:
        return self not in {Outcome.RESOLVED, Outcome.INFRA_ERROR}


@dataclass(frozen=True)
class Budget:
    wall_seconds: int
    max_steps: int
    max_tokens: int
    max_cost_usd: float


@dataclass(frozen=True)
class Setup:
    install: tuple[str, ...]
    test_cmd: str


@dataclass(frozen=True)
class Grading:
    mode: str
    pass_to_pass: tuple[str, ...] | str
    allowed_paths: tuple[str, ...]
    forbidden_paths: tuple[str, ...]
    test_patch: Path | None = None
    test_patch_sha256: str | None = None
    fail_to_pass: tuple[str, ...] = ()
    expected_answers: tuple[str, ...] = ()
    mutants: tuple[Path, ...] = ()
    mutation_threshold: float | None = None


@dataclass(frozen=True)
class Task:
    id: str
    version: int
    category: str
    source: str
    language: str
    repo_url: str
    base_commit: str
    commit_date: str
    image: str
    issue: str
    setup: Setup
    grading: Grading
    budget: Budget
    difficulty: str
    holdout: bool
    root: Path
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def local_repo(self) -> Path | None:
        candidate = self.root / "repo"
        return candidate if candidate.is_dir() else None

    @property
    def task_set_key(self) -> str:
        digest = self.grading.test_patch_sha256 or self.grading.mode
        return f"{self.id}@{self.version}:{digest}"