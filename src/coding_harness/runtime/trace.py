"""Append-only trace writer for eval runs and the baseline agent."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from .redaction import redact_text, redact_value


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class TraceRecorder:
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
        now = datetime.now(timezone.utc)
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
            try:
                self._on_event(event)
            except Exception:  # noqa: BLE001 - logging must not break the run
                pass

    def session_started(
        self,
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
        self, checkpoint_id: str, state_json: str, *, at_seq: int, step: int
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

    def checkpoint_loaded(self, checkpoint_id: str, *, at_seq: int) -> None:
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

    def session_resumed(self, checkpoint_id: str, *, from_seq: int) -> None:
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
        self,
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
        self,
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
        self,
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

    def approval_requested(
        self,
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
        self,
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

    def turn_started(self, input_text: str, turn: int = 1) -> None:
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

    def state_transition(self, source: str, target: str, *, turn: int, step: int) -> None:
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

    def context_assembled(self, envelope: dict, messages: list[dict], *, turn: int, step: int) -> None:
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
        self,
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
        self,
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
        self,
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

    def tool_requested(self, call_id: str, name: str, args: dict, *, turn: int, step: int) -> None:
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
        self,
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
        self,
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

    def fs_patch_applied(self, patch_text: str, files: list[dict], *, turn: int, step: int) -> None:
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
        self,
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

    def turn_ended(self, outcome: str, final_text: str | None, *, turn: int, step: int) -> None:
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

    def session_ended(self, reason: str, metrics: dict) -> None:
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

    def close(self) -> None:
        self._handle.close()