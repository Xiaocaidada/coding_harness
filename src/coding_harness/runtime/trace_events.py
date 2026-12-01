"""Session, context, and model event construction."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .trace_writer import _canonical, _sha

if TYPE_CHECKING:
    from .trace_writer import TraceSink


class SessionEvents:
    def session_started(
        self: TraceSink,
        *,
        harness_version: str,
        harness_commit: str,
        model: dict,
        workspace: dict,
        runtime: dict,
        sandbox: dict,
    ) -> None:
        self.add(
            "session.started",
            {
                "harness": {"version": harness_version, "commit": harness_commit},
                "model": model,
                "workspace": workspace,
                "runtime": runtime,
                "sandbox": sandbox,
            },
            span_id="sp_session",
            parent_span_id=None,
            turn=0,
            step=0,
            actor_kind="harness",
            actor_id="runtime",
        )

    def checkpoint_saved(
        self: TraceSink,
        checkpoint_id: str,
        state_json: str,
        *,
        at_seq: int,
        step: int,
    ) -> None:
        self.add(
            "checkpoint.saved",
            {
                "checkpoint_id": checkpoint_id,
                "state_blob": self.blob(state_json),
                "at_seq": max(1, at_seq),
            },
            span_id="sp_session",
            parent_span_id=None,
            turn=1,
            step=step,
            actor_kind="harness",
            actor_id="runtime",
        )

    def checkpoint_loaded(
        self: TraceSink, checkpoint_id: str, *, at_seq: int
    ) -> None:
        self.add(
            "checkpoint.loaded",
            {"checkpoint_id": checkpoint_id, "at_seq": max(1, at_seq)},
            span_id="sp_session",
            parent_span_id=None,
            turn=1,
            step=0,
            actor_kind="harness",
            actor_id="runtime",
        )

    def session_resumed(
        self: TraceSink, checkpoint_id: str, *, from_seq: int
    ) -> None:
        self.add(
            "session.resumed",
            {"checkpoint_id": checkpoint_id, "from_seq": max(1, from_seq)},
            span_id="sp_session",
            parent_span_id=None,
            turn=1,
            step=0,
            actor_kind="harness",
            actor_id="runtime",
        )

    def subagent_started(
        self: TraceSink,
        role: str,
        *,
        model: str,
        budget_tokens: int,
        budget_wall_ms: int,
        turn: int = 1,
        step: int = 0,
    ) -> None:
        self.add(
            "subagent.started",
            {
                "role": role,
                "model": model,
                "budget_tokens": max(0, budget_tokens),
                "budget_wall_ms": max(0, budget_wall_ms),
            },
            span_id=f"sp_subagent_{role}",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="agent",
            actor_id=role,
        )

    def subagent_ended(
        self: TraceSink,
        role: str,
        *,
        status: str,
        tokens_in: int,
        tokens_out: int,
        cost_usd: float,
        wall_ms: int,
        output_blob: str | None,
        fallback: bool,
        turn: int = 1,
        step: int = 0,
    ) -> None:
        self.add(
            "subagent.ended",
            {
                "role": role,
                "status": status,
                "tokens_in": max(0, tokens_in),
                "tokens_out": max(0, tokens_out),
                "cost_usd": max(0.0, float(cost_usd)),
                "wall_ms": max(0, wall_ms),
                "output_blob": output_blob,
                "fallback": bool(fallback),
            },
            span_id=f"sp_subagent_{role}",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="agent",
            actor_id=role,
        )

    def plan_created(
        self: TraceSink,
        plan_id: str,
        *,
        plan_sha: str,
        plan_blob: str,
        valid: bool,
        turn: int = 1,
        step: int = 0,
    ) -> None:
        self.add(
            "plan.created",
            {
                "plan_id": plan_id,
                "plan_sha": plan_sha,
                "plan_blob": plan_blob,
                "valid": bool(valid),
            },
            span_id="sp_subagent_planner",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="agent",
            actor_id="planner",
        )

    def turn_started(self: TraceSink, input_text: str, turn: int = 1) -> None:
        self.add(
            "turn.started",
            {"input_text": input_text, "input_sha": _sha(input_text)},
            span_id=f"sp_turn{turn}",
            parent_span_id="sp_session",
            turn=turn,
            step=0,
            actor_kind="user",
            actor_id="local",
        )

    def state_transition(
        self: TraceSink,
        source: str,
        target: str,
        *,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "state.transition",
            {"from": source, "to": target},
            span_id=f"sp_turn{turn}",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="runtime",
        )

    def context_assembled(
        self: TraceSink,
        envelope: dict,
        messages: list[dict],
        *,
        turn: int,
        step: int,
    ) -> None:
        rendered = _canonical(messages)
        self.add(
            "context.assembled",
            {
                "envelope_id": envelope["envelope_id"],
                "parent_envelope_sha": envelope["parent_envelope_sha"],
                "envelope_blob": self.blob(_canonical(envelope)),
                "builder_version": envelope["builder"]["builder_version"],
                "renderer_version": envelope["renderer_version"],
                "rendered_sha": _sha(rendered),
                "rendered_blob": self.blob(rendered),
                "estimated_input": envelope["accounting"]["estimated_input"],
                "prefix_tokens": envelope["cache"]["prefix_tokens"],
                "expected_hit_tokens": envelope["cache"]["expected_hit_tokens"],
                "section_summary": [
                    {
                        "name": section["name"],
                        "rendered_tokens": section["rendered_tokens"],
                        "rendered_sha": section["rendered_sha"],
                        "item_count": len(section["items"]),
                    }
                    for section in envelope["sections"]
                ],
                "warnings": envelope["warnings"],
            },
            span_id=f"sp_step{step}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="context-builder",
        )

    def model_request(
        self: TraceSink,
        envelope: dict,
        *,
        provider: str,
        model: str,
        params: dict,
        messages_sha: str,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "model.request",
            {
                "envelope_id": envelope["envelope_id"],
                "provider": provider,
                "model": model,
                "params": params,
                "messages_sha": messages_sha,
                "cache_prefix_sha": envelope["cache"]["prefix_sha"],
                "attempt": 1,
            },
            span_id=f"sp_step{step}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="model-gateway",
        )

    def model_response(
        self: TraceSink,
        envelope: dict,
        *,
        provider: str,
        model: str,
        response_id: str,
        finish_reason: str,
        usage: dict,
        latency_ms: int,
        raw: str,
        content_text: str | None,
        tool_calls: list[dict],
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "model.response",
            {
                "envelope_id": envelope["envelope_id"],
                "provider": provider,
                "model": model,
                "response_id": response_id,
                "finish_reason": finish_reason,
                "usage": usage,
                "latency_ms": latency_ms,
                "raw_blob": self.blob(raw),
                "content_text": content_text,
                "tool_calls": tool_calls,
            },
            span_id=f"sp_step{step}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="model",
            actor_id=model,
        )

    def model_error(
        self: TraceSink,
        *,
        code: str,
        message: str,
        retryable: bool,
        attempt: int,
        provider: str,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "model.error",
            {
                "code": code,
                "message": message[:1_000],
                "retryable": retryable,
                "attempt": attempt,
                "provider": provider,
            },
            span_id=f"sp_step{step}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="model-gateway",
        )

    def turn_ended(
        self: TraceSink,
        outcome: str,
        final_text: str | None,
        *,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "turn.ended",
            {"outcome": outcome, "final_text": final_text},
            span_id=f"sp_turn{turn}",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="runtime",
        )

    def session_ended(
        self: TraceSink, reason: str, metrics: dict
    ) -> None:
        self.add(
            "session.ended",
            {"reason": reason, "metrics": metrics},
            span_id="sp_session",
            parent_span_id=None,
            turn=1,
            step=metrics.get("steps", 0),
            actor_kind="harness",
            actor_id="runtime",
        )