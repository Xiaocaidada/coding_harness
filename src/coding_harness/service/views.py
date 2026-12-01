"""Read-only session views: info, events, stats, and metrics."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from coding_harness.observability.metrics import SessionMetrics, aggregate_events
from coding_harness.runtime.loop import BaselineResult

from .models import SessionInfo
from .records import info_from_entry

if TYPE_CHECKING:
    from .service import HarnessService


def get(service: HarnessService, session_id: str) -> SessionInfo:
    with service._lock:
        record = service._sessions.get(session_id)
        if record is not None:
            return record.info
    entry = service.registry.get(session_id)
    if entry is None:
        raise KeyError(f"unknown session: {session_id}")
    return info_from_entry(entry)


def list_sessions(service: HarnessService) -> list[SessionInfo]:
    with service._lock:
        infos = {
            session_id: record.info
            for session_id, record in service._sessions.items()
        }
    for entry in service.registry.list():
        infos.setdefault(entry.session_id, info_from_entry(entry))
    return sorted(
        infos.values(),
        key=lambda info: (info.started_at or "", info.session_id),
    )


def wait(
    service: HarnessService,
    session_id: str,
    timeout: float | None = None,
) -> SessionInfo:
    with service._lock:
        record = service._sessions.get(session_id)
    if record is not None:
        record.done_event.wait(timeout)
    return get(service, session_id)


def events(
    service: HarnessService, session_id: str, after_seq: int = 0
) -> list[dict]:
    with service._lock:
        record = service._sessions.get(session_id)
        trace_dir = record.spec.trace_dir if record is not None else None
    if trace_dir is None:
        entry = service.registry.get(session_id)
        if entry is None:
            raise KeyError(f"unknown session: {session_id}")
        trace_dir = Path(entry.trace_dir)
    path = trace_dir / "events.jsonl"
    if not path.is_file():
        return []
    events_out: list[dict] = []
    for line in path.read_text(
        encoding="utf-8", errors="replace"
    ).splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if int(event.get("seq", 0)) <= after_seq:
            continue
        events_out.append(event)
    return events_out


def session_metrics(service: HarnessService, session_id: str) -> dict:
    info = get(service, session_id)
    return aggregate_events(
        events(service, session_id),
        session_id=session_id,
        status=info.status.value,
    ).as_dict()


def all_session_metrics(
    service: HarnessService,
) -> list[SessionMetrics]:
    return [
        aggregate_events(
            events(service, info.session_id),
            session_id=info.session_id,
            status=info.status.value,
        )
        for info in list_sessions(service)
    ]


def stats(service: HarnessService, session_id: str) -> dict:
    with service._lock:
        record = service._sessions.get(session_id)
        info = record.info if record is not None else None
        result = record.result if record is not None else None
    if info is not None and result is not None:
        payload = stats_payload(info, result)
        payload["metrics"] = session_metrics(service, session_id)
        return payload
    entry = service.registry.get(session_id)
    if entry is None:
        raise KeyError(f"unknown session: {session_id}")
    payload_stats: dict = {
        "session_id": entry.session_id,
        "task_id": entry.task_id,
        "status": entry.status,
        "end_reason": entry.end_reason,
    }
    if service.state_root is not None:
        path = service.state_root / "sessions" / session_id / "stats.json"
        if path.is_file():
            payload_stats.update(
                json.loads(path.read_text(encoding="utf-8"))
            )
    return payload_stats


def close(service: HarnessService) -> None:
    service.registry.close()


def stats_payload(info: SessionInfo, result: BaselineResult) -> dict:
    return {
        "session_id": info.session_id,
        "task_id": info.task_id,
        "status": info.status.value,
        "step": info.step,
        "end_reason": info.end_reason,
        "answer": result.answer,
        "steps": result.steps,
        "tool_calls": result.tool_calls,
        "tool_errors": result.tool_errors,
        "duplicate_calls": result.duplicate_calls,
        "tokens_in": result.tokens_in,
        "tokens_out": result.tokens_out,
        "cost_usd": result.cost_usd,
        "pricing_version": result.pricing_version,
        "duration_ms": result.duration_ms,
        "retrieved_files": result.retrieved_files,
        "retrieval_hits": result.retrieval_hits,
        "compactions": result.compactions,
        "tokenizer_id": result.tokenizer_id,
        "trace_path": str(result.trace_path),
    }