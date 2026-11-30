"""Durable session state and SQLite checkpoints for resumable runs."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class SessionState:
    """Everything the loop needs to continue after a process restart."""

    session_id: str
    task_id: str
    run_id: str
    step: int
    history: list[dict]
    tool_results: list[dict]
    parent_envelope: dict | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    guard_state: dict
    applied_patches: tuple[str, ...] = ()
    repo_map: str = ""
    container_id: str | None = None
    status: str = "running"
    last_seq: int = 0
    pricing_version: str = "unpriced"
    wall_ms: int = 0

    def to_json(self) -> str:
        payload = {
            "session_id": self.session_id,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "step": self.step,
            "history": self.history,
            "tool_results": self.tool_results,
            "parent_envelope": self.parent_envelope,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cost_usd": self.cost_usd,
            "guard_state": self.guard_state,
            "applied_patches": list(self.applied_patches),
            "repo_map": self.repo_map,
            "container_id": self.container_id,
            "status": self.status,
            "last_seq": self.last_seq,
            "pricing_version": self.pricing_version,
            "wall_ms": self.wall_ms,
        }
        return json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )

    @classmethod
    def from_json(cls, text: str) -> "SessionState":
        payload = json.loads(text)
        return cls(
            session_id=str(payload["session_id"]),
            task_id=str(payload["task_id"]),
            run_id=str(payload["run_id"]),
            step=int(payload["step"]),
            history=list(payload.get("history", [])),
            tool_results=list(payload.get("tool_results", [])),
            parent_envelope=payload.get("parent_envelope"),
            tokens_in=int(payload.get("tokens_in", 0)),
            tokens_out=int(payload.get("tokens_out", 0)),
            cost_usd=float(payload.get("cost_usd", 0.0)),
            guard_state=dict(payload.get("guard_state", {})),
            applied_patches=tuple(payload.get("applied_patches", [])),
            repo_map=str(payload.get("repo_map", "")),
            container_id=payload.get("container_id"),
            status=str(payload.get("status", "running")),
            last_seq=int(payload.get("last_seq", 0)),
            pricing_version=str(payload.get("pricing_version", "unpriced")),
            wall_ms=int(payload.get("wall_ms", 0)),
        )


@dataclass(frozen=True)
class LoadedCheckpoint:
    checkpoint_id: str
    state: SessionState


class CheckpointStore:
    """Small SQLite store; one row per step, plus call-level idempotency data."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                run_id TEXT NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                session_id TEXT NOT NULL,
                step INTEGER NOT NULL,
                checkpoint_id TEXT NOT NULL,
                state_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (session_id, step)
            );
            CREATE TABLE IF NOT EXISTS tool_calls (
                session_id TEXT NOT NULL,
                call_id TEXT NOT NULL,
                step INTEGER NOT NULL,
                name TEXT NOT NULL,
                signature TEXT NOT NULL,
                status TEXT NOT NULL,
                result_json TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, call_id)
            );
            CREATE INDEX IF NOT EXISTS idx_tool_calls_signature
                ON tool_calls(session_id, signature);
            CREATE TABLE IF NOT EXISTS patches (
                session_id TEXT NOT NULL,
                patch_sha TEXT NOT NULL,
                applied_at TEXT NOT NULL,
                PRIMARY KEY (session_id, patch_sha)
            );
            """
        )

    def save_checkpoint(self, state: SessionState) -> str:
        state_json = state.to_json()
        digest = sha256(state_json.encode("utf-8")).hexdigest()
        checkpoint_id = f"cp_{state.step:04d}_{digest[:12]}"
        now = _utc_now()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO sessions(session_id, task_id, run_id, status, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    status=excluded.status,
                    updated_at=excluded.updated_at
                """,
                (state.session_id, state.task_id, state.run_id, state.status, now),
            )
            self._conn.execute(
                """
                INSERT OR REPLACE INTO checkpoints(
                    session_id, step, checkpoint_id, state_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (state.session_id, state.step, checkpoint_id, state_json, now),
            )
        return checkpoint_id

    def load_latest(self, session_id: str | None = None) -> LoadedCheckpoint | None:
        if session_id is None:
            row = self._conn.execute(
                "SELECT checkpoint_id, state_json FROM checkpoints ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        else:
            row = self._conn.execute(
                """
                SELECT checkpoint_id, state_json FROM checkpoints
                WHERE session_id = ? ORDER BY step DESC LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return LoadedCheckpoint(
            checkpoint_id=str(row["checkpoint_id"]),
            state=SessionState.from_json(str(row["state_json"])),
        )

    def record_tool_call(
        self,
        *,
        session_id: str,
        call_id: str,
        step: int,
        name: str,
        signature: str,
        status: str,
        result: dict[str, Any] | None,
    ) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO tool_calls(
                    session_id, call_id, step, name, signature, status, result_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    call_id,
                    step,
                    name,
                    signature,
                    status,
                    json.dumps(result, ensure_ascii=False) if result is not None else None,
                    _utc_now(),
                ),
            )

    def get_tool_result(
        self,
        *,
        session_id: str,
        call_id: str | None = None,
        signature: str | None = None,
        step: int | None = None,
    ) -> dict[str, Any] | None:
        step_clause = " AND step = ?" if step is not None else ""
        if call_id is not None:
            params: tuple[Any, ...] = (session_id, call_id)
            if step is not None:
                params += (step,)
            row = self._conn.execute(
                f"""
                SELECT result_json FROM tool_calls
                WHERE session_id = ? AND call_id = ? AND status = 'completed'
                {step_clause}
                """,
                params,
            ).fetchone()
        elif signature is not None:
            params = (session_id, signature)
            if step is not None:
                params += (step,)
            row = self._conn.execute(
                f"""
                SELECT result_json FROM tool_calls
                WHERE session_id = ? AND signature = ? AND status = 'completed'
                {step_clause}
                ORDER BY step DESC LIMIT 1
                """,
                params,
            ).fetchone()
        else:
            return None
        if row is None or row["result_json"] is None:
            return None
        return json.loads(str(row["result_json"]))

    def record_patch(self, *, session_id: str, patch_sha: str) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO patches(session_id, patch_sha, applied_at)
                VALUES (?, ?, ?)
                """,
                (session_id, patch_sha, _utc_now()),
            )

    def applied_patches(self, session_id: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT patch_sha FROM patches WHERE session_id = ?", (session_id,)
        ).fetchall()
        return {str(row["patch_sha"]) for row in rows}

    def set_status(self, session_id: str, status: str) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE session_id = ?",
                (status, _utc_now(), session_id),
            )

    def close(self) -> None:
        self._conn.close()