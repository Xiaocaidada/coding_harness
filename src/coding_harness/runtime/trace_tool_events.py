"""Approval, tool, policy, filesystem, and budget event construction."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .trace_writer import _canonical, _sha

if TYPE_CHECKING:
    from .trace_writer import TraceSink


class ToolEvents:
    def approval_requested(
        self: TraceSink,
        approval_id: str,
        *,
        call_id: str,
        risk_tier: str,
        summary: str,
        diff_blob: str | None,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "approval.requested",
            {
                "approval_id": approval_id,
                "call_id": call_id,
                "risk_tier": risk_tier,
                "summary": summary,
                "diff_blob": diff_blob,
            },
            span_id=f"sp_tool{call_id}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="policy",
        )

    def approval_resolved(
        self: TraceSink,
        approval_id: str,
        *,
        decision: str,
        scope: str = "once",
        latency_ms: int = 0,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "approval.resolved",
            {
                "approval_id": approval_id,
                "decision": decision,
                "scope": scope,
                "latency_ms": latency_ms,
            },
            span_id=f"sp_tool{approval_id}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="user",
            actor_id="local",
        )

    def tool_requested(
        self: TraceSink,
        call_id: str,
        name: str,
        args: dict,
        *,
        turn: int,
        step: int,
    ) -> None:
        args_sha = _sha(_canonical(args))
        self.add(
            "tool.requested",
            {
                "call_id": call_id,
                "name": name,
                "args": args,
                "args_sha": args_sha,
                "schema_valid": True,
            },
            span_id=f"sp_tool{call_id}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="agent",
            actor_id="main",
        )

    def policy_decision(
        self: TraceSink,
        call_id: str,
        *,
        action: str,
        risk_tier: str,
        decision: str = "allow",
        rule_id: str = "baseline_sandbox",
        reason: str = "baseline runs inside a network-isolated container",
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "policy.decision",
            {
                "call_id": call_id,
                "action": action,
                "risk_tier": risk_tier,
                "mode": "full_auto",
                "decision": decision,
                "rule_id": rule_id,
                "reason": reason,
            },
            span_id=f"sp_tool{call_id}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="policy",
        )

    def tool_completed(
        self: TraceSink,
        call_id: str,
        *,
        name: str,
        status: str,
        exit_code: int | None,
        duration_ms: int,
        stdout: str,
        stderr: str,
        truncated: bool,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "tool.completed",
            {
                "call_id": call_id,
                "name": name,
                "status": status,
                "exit_code": exit_code,
                "duration_ms": duration_ms,
                "stdout_blob": self.blob(stdout) if stdout else None,
                "stderr_blob": self.blob(stderr) if stderr else None,
                "stdout_bytes": len(stdout.encode("utf-8")),
                "stderr_bytes": len(stderr.encode("utf-8")),
                "truncated": truncated,
                "artifacts": [],
            },
            span_id=f"sp_tool{call_id}",
            parent_span_id=f"sp_turn{turn}",
            turn=turn,
            step=step,
            actor_kind="tool",
            actor_id=name,
        )

    def fs_patch_applied(
        self: TraceSink,
        patch_text: str,
        files: list[dict],
        *,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "fs.patch.applied",
            {
                "patch_sha": _sha(patch_text),
                "files": files,
                "diff_blob": self.blob(patch_text),
            },
            span_id=f"sp_turn{turn}",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="workspace",
        )

    def budget_updated(
        self: TraceSink,
        *,
        tokens_in: int,
        tokens_out: int,
        cost_usd: float,
        steps: int,
        remaining_tokens: int,
        cap_tokens: int,
        cap_cost_usd: float,
        turn: int,
        step: int,
    ) -> None:
        self.add(
            "budget.updated",
            {
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cost_usd": cost_usd,
                "steps": steps,
                "remaining_tokens": max(0, remaining_tokens),
                "cap_tokens": cap_tokens,
                "cap_cost_usd": cap_cost_usd,
            },
            span_id=f"sp_turn{turn}",
            parent_span_id="sp_session",
            turn=turn,
            step=step,
            actor_kind="harness",
            actor_id="runtime",
        )