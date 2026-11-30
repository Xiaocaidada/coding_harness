"""Managed filesystem layout for daemon-owned sessions."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SessionLayout:
    root: Path
    workspace: Path
    trace_dir: Path
    meta_path: Path
    stats_path: Path


def create(state_root: Path, session_id: str) -> SessionLayout:
    root = (state_root / "sessions" / session_id).resolve()
    root.mkdir(parents=True, exist_ok=True)
    trace_dir = root / "traces"
    trace_dir.mkdir(exist_ok=True)
    workspace = root / "workspace"
    workspace.mkdir(exist_ok=True)
    return SessionLayout(
        root=root,
        workspace=workspace,
        trace_dir=trace_dir,
        meta_path=root / "meta.json",
        stats_path=root / "stats.json",
    )


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    os.replace(tmp, path)