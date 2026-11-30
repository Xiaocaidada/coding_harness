import json
from collections import Counter

from coding_harness.observability.logging import format_trace_event
from coding_harness.observability.metrics import (
    aggregate_events,
    render_prometheus,
)


def _event(
    event_type: str,
    *,
    step: int = 1,
    data: dict | None = None,
) -> dict:
    return {
        "ts": "2026-11-30T00:00:00Z",
        "session_id": "s1",
        "type": event_type,
        "step": step,
        "turn": 1,
        "data": data or {},
    }


def _events() -> list[dict]:
    return [
        _event("model.request"),
        _event(
            "model.response",
            data={
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "cached_tokens": 2,
                },
                "latency_ms": 120,
                "content_text": "secret model text",
            },
        ),
        _event(
            "policy.decision",
            data={"call_id": "c1", "risk_tier": "read", "decision": "allow"},
        ),
        _event(
            "tool.completed",
            data={
                "call_id": "c1",
                "name": "read_file",
                "status": "ok",
                "duration_ms": 30,
                "stdout": "secret tool output",
            },
        ),
        _event("approval.requested", data={"call_id": "c2", "risk_tier": "exec"}),
        _event("approval.resolved", data={"decision": "approved"}),
        _event(
            "session.ended",
            step=2,
            data={
                "reason": "completed",
                "metrics": {
                    "steps": 2,
                    "tool_calls": 1,
                    "tool_errors": 0,
                    "tokens_in": 10,
                    "tokens_out": 5,
                    "cost_usd": 0.01,
                    "wall_ms": 1500,
                },
            },
        ),
    ]


def test_aggregate_events_counts_and_latency() -> None:
    metrics = aggregate_events(_events())

    assert metrics.steps == 2
    assert metrics.model_requests == 1
    assert metrics.model_responses == 1
    assert metrics.model_errors == 0
    assert metrics.tool_calls == 1
    assert metrics.tool_errors == 0
    assert metrics.tokens_in == 10
    assert metrics.tokens_out == 5
    assert metrics.cached_tokens == 2
    assert metrics.cost_usd == 0.01
    assert metrics.wall_ms == 1500
    assert metrics.tool_calls_by_name == {"read_file": 1}
    assert metrics.tool_calls_by_risk == {"read": 1}
    assert metrics.tool_calls_by_tool_risk == {"read_file": {"read": 1}}
    assert metrics.approvals_requested == 1
    assert metrics.approvals_approved == 1
    summary = metrics.as_dict()["model_latency"]
    assert summary["p50_ms"] == 120
    assert summary["p95_ms"] == 120


def test_prometheus_includes_aggregates_and_histograms() -> None:
    metrics = aggregate_events(_events())

    text = render_prometheus([metrics], Counter({"completed": 1}))

    assert 'harness_sessions_total{status="completed"} 1' in text
    assert "harness_session_steps_total 2" in text
    assert 'harness_model_calls_total{result="ok"} 1' in text
    assert 'harness_tokens_total{direction="in"} 10' in text
    assert 'harness_tool_calls_total{risk="read",tool="read_file"} 1' in text
    assert 'harness_approvals_total{decision="approved"} 1' in text
    assert "harness_model_latency_seconds_count 1" in text
    assert "harness_tool_latency_seconds_count 1" in text


def test_format_trace_event_drops_payloads() -> None:
    for event in _events():
        payload = format_trace_event(event)
        rendered = json.dumps(payload)
        assert "secret model text" not in rendered
        assert "secret tool output" not in rendered
        assert "stdout" not in payload
        assert "content_text" not in payload

    tool = format_trace_event(_events()[3])
    assert tool["tool"] == "read_file"
    assert tool["latency_ms"] == 30
    assert tool["status"] == "ok"