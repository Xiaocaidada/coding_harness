"""Configuration for the local session daemon."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from coding_harness.eval.sandbox import DockerSandbox
from coding_harness.runtime.model import ModelConfig


@dataclass(frozen=True)
class DaemonConfig:
    state_dir: Path
    tasks_dir: Path
    token: str = field(repr=False)
    model_config: ModelConfig
    workspace_root: Path | None = None
    default_image: str = "coding-harness-eval-py312:m0"
    harness_commit: str = "uncommitted"
    max_sessions: int = 4
    max_body_bytes: int = 1_048_576
    max_steps_limit: int = 100
    approval_timeout_s: float = 300.0
    shutdown_timeout_s: float = 10.0
    session_wall_seconds: int = 900
    session_max_tokens: int = 200_000
    session_max_cost_usd: float = 0.5
    sandbox_factory: Callable[[], DockerSandbox] = DockerSandbox