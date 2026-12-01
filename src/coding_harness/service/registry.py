"""SQLite session registry with a single active lease per workspace."""

from __future__ import annotations

import builtins
import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ACTIVE_STATUSES = (
    "created",
    "running",
    "waiting_approval",
    "interrupted",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    trace_dir TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_error TEXT,
    lease_owner TEXT,
    lease_until TEXT,
    end_reason TEXT,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_active_workspace
    ON sessions(workspace_path)
    WHERE status IN ('created', 'running', 'waiting_approval', 'interrupted');
CREATE INDEX IF NOT EXISTS idx_sessions_status
    ON sessions(status);
"""


class RegistryError(RuntimeError):
    pass


class SessionExistsError(RegistryError):
    pass


class WorkspaceLeasedError(RegistryError):
    def __init__(self, workspace: str) -> None:
        super().__init__(f"workspace already has an active session: {workspace}")
        self.workspace = workspace


def normalize_workspace(path: Path | str) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class RegistryEntry:
    session_id: str
    task_id: str
    status: str
    workspace_path: str
    trace_dir: str
    model: str
    created_at: str
    updated_at: str
    last_error: str | None = None
    lease_owner: str | None = None
    lease_until: str | None = None
    end_reason: str | None = None
    meta: dict | None = None


class SessionRegistry:
    """One process-wide registry; every mutation is serialized by a lock."""

    def __init__(self, path: Path | str | None) -> None:
        self.path = Path(path) if path is not None else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            target = str(self.path)
        else:
            target = ":memory:"
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def create(self, entry: RegistryEntry) -> None:
        with self._lock:
            if self.get(entry.session_id) is not None:
                raise SessionExistsError(
                    f"session already exists: {entry.session_id}"
                )
            if self.find_active_by_workspace(entry.workspace_path) is not None:
                raise WorkspaceLeasedError(entry.workspace_path)
            try:
                self._conn.execute(
                    """
                    INSERT INTO sessions (
                        session_id, task_id, status, workspace_path, trace_dir,
                        model, created_at, updated_at, last_error, lease_owner,
                        lease_until, end_reason, meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.session_id,
                        entry.task_id,
                        entry.status,
                        entry.workspace_path,
                        entry.trace_dir,
                        entry.model,
                        entry.created_at,
                        entry.updated_at,
                        entry.last_error,
                        entry.lease_owner,
                        entry.lease_until,
                        entry.end_reason,
                        json.dumps(entry.meta or {}, ensure_ascii=False),
                    ),
                )
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                self._conn.rollback()
                raise WorkspaceLeasedError(entry.workspace_path) from exc

    def update(
        self,
        session_id: str,
        *,
        status: str | None = None,
        last_error: str | None = None,
        end_reason: str | None = None,
        lease_owner: str | None = None,
        lease_until: str | None = None,
        meta: dict | None = None,
        clear_last_error: bool = False,
        clear_end_reason: bool = False,
    ) -> None:
        fields: list[str] = ["updated_at = ?"]
        values: list[object] = [_utc_now()]
        for column, value in (
            ("status", status),
            ("last_error", last_error),
            ("end_reason", end_reason),
            ("lease_owner", lease_owner),
            ("lease_until", lease_until),
        ):
            if value is not None:
                fields.append(f"{column} = ?")
                values.append(value)
        if clear_last_error:
            fields.append("last_error = NULL")
        if clear_end_reason:
            fields.append("end_reason = NULL")
        if meta is not None:
            fields.append("meta_json = ?")
            values.append(json.dumps(meta, ensure_ascii=False))
        values.append(session_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE sessions SET {', '.join(fields)} WHERE session_id = ?",
                values,
            )
            self._conn.commit()

    def get(self, session_id: str) -> RegistryEntry | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return _row_to_entry(row) if row is not None else None

    def list(self) -> builtins.list[RegistryEntry]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions ORDER BY created_at, session_id"
            ).fetchall()
        return [_row_to_entry(row) for row in rows]

    def find_active_by_workspace(
        self, workspace_path: str
    ) -> RegistryEntry | None:
        placeholders = ", ".join("?" for _ in ACTIVE_STATUSES)
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT * FROM sessions
                WHERE workspace_path = ? AND status IN ({placeholders})
                ORDER BY created_at
                LIMIT 1
                """,
                (workspace_path, *ACTIVE_STATUSES),
            ).fetchone()
        return _row_to_entry(row) if row is not None else None

    def recover_running(self) -> builtins.list[RegistryEntry]:
        """Mark sessions left running by a dead process as interrupted."""
        now = _utc_now()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM sessions
                WHERE status IN ('running', 'waiting_approval')
                """
            ).fetchall()
            if not rows:
                return []
            ids = [row["session_id"] for row in rows]
            placeholders = ", ".join("?" for _ in ids)
            self._conn.execute(
                f"""
                UPDATE sessions
                SET status = 'interrupted', end_reason = 'interrupted',
                    updated_at = ?
                WHERE session_id IN ({placeholders})
                """,
                (now, *ids),
            )
            self._conn.commit()
        recovered: builtins.list[RegistryEntry] = []
        for session_id in ids:
            entry = self.get(session_id)
            if entry is not None:
                recovered.append(entry)
        return recovered

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def _row_to_entry(row: sqlite3.Row) -> RegistryEntry:
    return RegistryEntry(
        session_id=str(row["session_id"]),
        task_id=str(row["task_id"]),
        status=str(row["status"]),
        workspace_path=str(row["workspace_path"]),
        trace_dir=str(row["trace_dir"]),
        model=str(row["model"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        last_error=row["last_error"],
        lease_owner=row["lease_owner"],
        lease_until=row["lease_until"],
        end_reason=row["end_reason"],
        meta=json.loads(row["meta_json"] or "{}"),
    )