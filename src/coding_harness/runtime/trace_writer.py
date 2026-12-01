"""Core trace writer: JSONL append, content-addressed blobs, seq recovery."""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Protocol

from .redaction import redact_text, redact_value


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class TraceSink(Protocol):
    """Writer surface used by the event mixins."""

    def add(
        self,
        event_type: str,
        data: dict,
        *,
        span_id: str,
        parent_span_id: str | None,
        turn: int,
        step: int,
        actor_kind: str,
        actor_id: str,
        annotations: list[dict] | None = None,
    ) -> None: ...

    def blob(self, text: str) -> str: ...


class TraceWriter:
    def __init__(
        self,
        directory: Path,
        session_id: str,
        *,
        append: bool = False,
        on_event: Callable[[dict], None] | None = None,
    ) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / "blobs").mkdir(exist_ok=True)
        self.session_id = session_id
        self._on_event = on_event
        self.seq = 0
        self.clock_ms = 0
        self._start = time.monotonic()
        path = self.directory / "events.jsonl"
        if append and path.exists():
            self._recover(path)
            self._handle = path.open("a", encoding="utf-8", newline="\n")
        else:
            self._handle = path.open("w", encoding="utf-8", newline="\n")

    def _recover(self, path: Path) -> None:
        """Resume after the last valid event; drop a torn tail."""
        raw = path.read_bytes()
        good = 0
        seq = 0
        clock = 0
        for line in raw.splitlines(keepends=True):
            if not line.endswith(b"\n"):
                break
            try:
                event = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                break
            if not isinstance(event, dict):
                break
            seq = int(event.get("seq", seq))
            clock = max(clock, int(event.get("monotonic_ms", 0)))
            good += len(line)
        if good != len(raw):
            with path.open("r+b") as handle:
                handle.truncate(good)
        self.seq = seq
        self.clock_ms = clock
        if clock:
            self._start = time.monotonic() - clock / 1000

    @property
    def events_path(self) -> Path:
        return self.directory / "events.jsonl"

    def blob(self, text: str) -> str:
        text = redact_text(text)
        digest = _sha(text)
        path = self.directory / "blobs" / f"{digest}.txt"
        if not path.exists():
            path.write_text(text, encoding="utf-8", newline="\n")
        return f"sha256:{digest}"

    def _timestamp(self) -> str:
        clock = int((time.monotonic() - self._start) * 1000)
        self.clock_ms = max(self.clock_ms, clock)
        now = datetime.now(UTC)
        return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"

    def add(
        self,
        event_type: str,
        data: dict,
        *,
        span_id: str,
        parent_span_id: str | None,
        turn: int,
        step: int,
        actor_kind: str,
        actor_id: str,
        annotations: list[dict] | None = None,
    ) -> None:
        self.seq += 1
        data = redact_value(data)
        event = {
            "schema_version": "1.0",
            "session_id": self.session_id,
            "seq": self.seq,
            "ts": self._timestamp(),
            "monotonic_ms": self.clock_ms,
            "type": event_type,
            "span_id": span_id,
            "parent_span_id": parent_span_id,
            "turn": turn,
            "step": step,
            "actor": {"kind": actor_kind, "id": actor_id},
            "data": data,
            "annotations": annotations or [],
        }
        self._handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        self._handle.flush()
        if self._on_event is not None:
            with contextlib.suppress(Exception):
                self._on_event(event)

    def close(self) -> None:
        self._handle.close()