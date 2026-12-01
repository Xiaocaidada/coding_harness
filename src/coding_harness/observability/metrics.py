"""Trace-derived session metrics and Prometheus rendering."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

_LATENCY_BUCKETS_S = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0)


@dataclass
class SessionMetrics:
    session_id: str = ""
    status: str = "unknown"
    steps: int = 0
    model_requests: int = 0
    model_responses: int = 0
    model_errors: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    approvals_requested: int = 0
    approvals_approved: int = 0
    approvals_denied: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens: int = 0
    cost_usd: float = 0.0
    wall_ms: int = 0
    model_latency_ms: list[int] = field(default_factory=list)
    tool_latency_ms: list[int] = field(default_factory=list)
    tool_calls_by_name: dict[str, int] = field(default_factory=dict)
    tool_errors_by_name: dict[str, int] = field(default_factory=dict)
    tool_calls_by_risk: dict[str, int] = field(default_factory=dict)
    tool_calls_by_tool_risk: dict[str, dict[str, int]] = field(
        default_factory=dict
    )
    policy_decisions: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "steps": self.steps,
            "model_requests": self.model_requests,
            "model_responses": self.model_responses,
            "model_errors": self.model_errors,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "approvals_requested": self.approvals_requested,
            "approvals_approved": self.approvals_approved,
            "approvals_denied": self.approvals_denied,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "cached_tokens": self.cached_tokens,
            "cost_usd": self.cost_usd,
            "wall_ms": self.wall_ms,
            "model_latency": _latency_summary(self.model_latency_ms),
            "tool_latency": _latency_summary(self.tool_latency_ms),
            "tool_calls_by_name": dict(sorted(self.tool_calls_by_name.items())),
            "tool_errors_by_name": dict(
                sorted(self.tool_errors_by_name.items())
            ),
            "tool_calls_by_risk": dict(sorted(self.tool_calls_by_risk.items())),
            "tool_calls_by_tool_risk": {
                tool: dict(sorted(risks.items()))
                for tool, risks in sorted(
                    self.tool_calls_by_tool_risk.items()
                )
            },
            "policy_decisions": dict(sorted(self.policy_decisions.items())),
        }


def _increment(target: dict[str, int], key: str) -> None:
    target[key] = target.get(key, 0) + 1


def _percentile(values: list[int], fraction: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[min(index, len(ordered) - 1)]


def _latency_summary(values: list[int]) -> dict:
    if not values:
        return {"count": 0, "p50_ms": 0, "p95_ms": 0, "max_ms": 0, "sum_ms": 0}
    return {
        "count": len(values),
        "p50_ms": _percentile(values, 0.50),
        "p95_ms": _percentile(values, 0.95),
        "max_ms": max(values),
        "sum_ms": sum(values),
    }


def aggregate_events(
    events: Iterable[dict],
    *,
    session_id: str = "",
    status: str = "unknown",
) -> SessionMetrics:
    metrics = SessionMetrics(session_id=session_id, status=status)
    risk_by_call: dict[str, str] = {}
    max_step = 0
    for event in events:
        data = event.get("data") or {}
        event_type = event.get("type", "")
        metrics.session_id = metrics.session_id or str(
            event.get("session_id", "")
        )
        max_step = max(max_step, int(event.get("step", 0) or 0))
        if event_type == "model.request":
            metrics.model_requests += 1
        elif event_type == "model.response":
            metrics.model_responses += 1
            usage = data.get("usage") or {}
            metrics.tokens_in += int(usage.get("input_tokens", 0) or 0)
            metrics.tokens_out += int(usage.get("output_tokens", 0) or 0)
            metrics.cached_tokens += int(usage.get("cached_tokens", 0) or 0)
            metrics.model_latency_ms.append(int(data.get("latency_ms", 0) or 0))
        elif event_type == "model.error":
            metrics.model_errors += 1
        elif event_type == "policy.decision":
            call_id = str(data.get("call_id", ""))
            risk = str(data.get("risk_tier", "unknown"))
            if call_id:
                risk_by_call[call_id] = risk
            _increment(
                metrics.policy_decisions,
                str(data.get("decision", "unknown")),
            )
        elif event_type == "tool.completed":
            metrics.tool_calls += 1
            name = str(data.get("name", "unknown"))
            risk = risk_by_call.get(str(data.get("call_id", "")), "unknown")
            _increment(metrics.tool_calls_by_name, name)
            _increment(metrics.tool_calls_by_risk, risk)
            metrics.tool_calls_by_tool_risk.setdefault(name, {})
            _increment(metrics.tool_calls_by_tool_risk[name], risk)
            metrics.tool_latency_ms.append(int(data.get("duration_ms", 0) or 0))
            if data.get("status") == "error":
                metrics.tool_errors += 1
                _increment(metrics.tool_errors_by_name, name)
        elif event_type == "approval.requested":
            metrics.approvals_requested += 1
        elif event_type == "approval.resolved":
            if data.get("decision") == "approved":
                metrics.approvals_approved += 1
            else:
                metrics.approvals_denied += 1
        elif event_type == "budget.updated":
            metrics.tokens_in = int(data.get("tokens_in", metrics.tokens_in))
            metrics.tokens_out = int(data.get("tokens_out", metrics.tokens_out))
            metrics.cost_usd = float(data.get("cost_usd", metrics.cost_usd))
        elif event_type == "session.ended":
            ended = data.get("metrics") or {}
            metrics.steps = int(ended.get("steps", metrics.steps))
            metrics.tool_calls = int(
                ended.get("tool_calls", metrics.tool_calls)
            )
            metrics.tool_errors = int(
                ended.get("tool_errors", metrics.tool_errors)
            )
            metrics.tokens_in = int(ended.get("tokens_in", metrics.tokens_in))
            metrics.tokens_out = int(
                ended.get("tokens_out", metrics.tokens_out)
            )
            metrics.cost_usd = float(ended.get("cost_usd", metrics.cost_usd))
            metrics.wall_ms = int(ended.get("wall_ms", metrics.wall_ms))
    if metrics.steps == 0:
        metrics.steps = max_step
    return metrics


def _labels(values: dict[str, str]) -> str:
    parts = []
    for key in sorted(values):
        value = (
            str(values[key])
            .replace("\\", "\\\\")
            .replace("\n", "\\n")
            .replace('"', '\\"')
        )
        parts.append(f'{key}="{value}"')
    return "{" + ",".join(parts) + "}" if parts else ""


def _fmt_bound(value: float) -> str:
    return f"{value:g}"


def _histogram_lines(
    name: str,
    help_text: str,
    values_ms: list[int],
) -> list[str]:
    lines = [f"# HELP {name} {help_text}", f"# TYPE {name} histogram"]
    total = len(values_ms)
    for bound in _LATENCY_BUCKETS_S:
        count = sum(1 for value in values_ms if value / 1000 <= bound)
        lines.append(f'{name}_bucket{{le="{_fmt_bound(bound)}"}} {count}')
    lines.append(f'{name}_bucket{{le="+Inf"}} {total}')
    lines.append(f"{name}_sum {sum(values_ms) / 1000:.6f}")
    lines.append(f"{name}_count {total}")
    return lines


def render_prometheus(
    sessions: Iterable[SessionMetrics],
    status_counts: Counter | dict[str, int],
) -> str:
    items = list(sessions)
    lines: list[str] = [
        "# HELP harness_sessions_total Sessions by status.",
        "# TYPE harness_sessions_total gauge",
    ]
    for status in sorted(status_counts):
        lines.append(
            f'harness_sessions_total{{status="{status}"}} '
            f"{status_counts[status]}"
        )

    lines += [
        "# HELP harness_session_steps_total Steps across sessions.",
        "# TYPE harness_session_steps_total counter",
        f"harness_session_steps_total {sum(item.steps for item in items)}",
        "# HELP harness_model_calls_total Model calls by result.",
        "# TYPE harness_model_calls_total counter",
        'harness_model_calls_total{result="ok"} '
        f"{sum(item.model_responses for item in items)}",
        'harness_model_calls_total{result="error"} '
        f"{sum(item.model_errors for item in items)}",
        "# HELP harness_tokens_total Tokens by direction.",
        "# TYPE harness_tokens_total counter",
        'harness_tokens_total{direction="in"} '
        f"{sum(item.tokens_in for item in items)}",
        'harness_tokens_total{direction="out"} '
        f"{sum(item.tokens_out for item in items)}",
        'harness_tokens_total{direction="cached"} '
        f"{sum(item.cached_tokens for item in items)}",
        "# HELP harness_cost_usd Estimated model cost.",
        "# TYPE harness_cost_usd gauge",
        f"harness_cost_usd {sum(item.cost_usd for item in items):.6f}",
    ]

    pair_counts: Counter = Counter()
    tool_errors: Counter = Counter()
    for item in items:
        for tool, risks in item.tool_calls_by_tool_risk.items():
            for risk, count in risks.items():
                pair_counts[(tool, risk)] += count
        for tool, count in item.tool_errors_by_name.items():
            tool_errors[tool] += count

    lines += [
        "# HELP harness_tool_calls_total Tool calls by tool and risk tier.",
        "# TYPE harness_tool_calls_total counter",
    ]
    for (tool, risk), count in sorted(pair_counts.items()):
        lines.append(
            f"harness_tool_calls_total"
            f"{_labels({'tool': tool, 'risk': risk})} {count}"
        )
    lines += [
        "# HELP harness_tool_errors_total Tool errors by tool.",
        "# TYPE harness_tool_errors_total counter",
    ]
    for tool, count in sorted(tool_errors.items()):
        lines.append(
            f"harness_tool_errors_total{_labels({'tool': tool})} {count}"
        )

    approvals = [
        ("requested", sum(item.approvals_requested for item in items)),
        ("approved", sum(item.approvals_approved for item in items)),
        ("denied", sum(item.approvals_denied for item in items)),
    ]
    lines += [
        "# HELP harness_approvals_total Approval outcomes.",
        "# TYPE harness_approvals_total counter",
    ]
    for decision, count in approvals:
        lines.append(
            f'harness_approvals_total{{decision="{decision}"}} {count}'
        )

    lines += _histogram_lines(
        "harness_model_latency_seconds",
        "Model call latency in seconds.",
        [value for item in items for value in item.model_latency_ms],
    )
    lines += _histogram_lines(
        "harness_tool_latency_seconds",
        "Tool execution latency in seconds.",
        [value for item in items for value in item.tool_latency_ms],
    )
    lines += _histogram_lines(
        "harness_session_wall_seconds",
        "Session wall time in seconds.",
        [item.wall_ms for item in items],
    )
    return "\n".join(lines) + "\n"