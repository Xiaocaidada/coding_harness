"""Structured stderr logs derived from trace events."""

from __future__ import annotations

import json
import sys


def format_trace_event(event: dict) -> dict:
    """Keep operational fields only; never copy tool args or outputs."""
    data = event.get("data") or {}
    payload: dict = {
        "ts": event.get("ts"),
        "session_id": event.get("session_id"),
        "event": event.get("type"),
        "step": event.get("step", 0),
        "turn": event.get("turn", 0),
    }
    event_type = payload["event"]
    if event_type == "model.response":
        usage = data.get("usage") or {}
        payload.update(
            {
                "provider": data.get("provider"),
                "model": data.get("model"),
                "finish_reason": data.get("finish_reason"),
                "latency_ms": data.get("latency_ms", 0),
                "tokens_in": usage.get("input_tokens", 0),
                "tokens_out": usage.get("output_tokens", 0),
            }
        )
    elif event_type == "model.error":
        payload.update(
            {
                "code": data.get("code"),
                "retryable": data.get("retryable"),
                "attempt": data.get("attempt"),
            }
        )
    elif event_type == "tool.completed":
        payload.update(
            {
                "tool": data.get("name"),
                "status": data.get("status"),
                "exit_code": data.get("exit_code"),
                "latency_ms": data.get("duration_ms", 0),
                "truncated": data.get("truncated"),
            }
        )
    elif event_type == "policy.decision":
        payload.update(
            {
                "risk_tier": data.get("risk_tier"),
                "decision": data.get("decision"),
                "rule_id": data.get("rule_id"),
            }
        )
    elif event_type == "approval.requested":
        payload.update(
            {
                "call_id": data.get("call_id"),
                "risk_tier": data.get("risk_tier"),
            }
        )
    elif event_type == "approval.resolved":
        payload.update(
            {
                "decision": data.get("decision"),
                "latency_ms": data.get("latency_ms", 0),
            }
        )
    elif event_type == "session.ended":
        metrics = data.get("metrics") or {}
        payload.update(
            {
                "reason": data.get("reason"),
                "steps": metrics.get("steps", 0),
                "tool_calls": metrics.get("tool_calls", 0),
                "tool_errors": metrics.get("tool_errors", 0),
                "tokens_in": metrics.get("tokens_in", 0),
                "tokens_out": metrics.get("tokens_out", 0),
                "cost_usd": metrics.get("cost_usd", 0.0),
                "wall_ms": metrics.get("wall_ms", 0),
            }
        )
    return payload


def emit_trace_event(event: dict) -> None:
    print(
        json.dumps(format_trace_event(event), ensure_ascii=False, sort_keys=True),
        file=sys.stderr,
        flush=True,
    )