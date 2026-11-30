"""Synthetic traces for deterministic fake-agent eval runs."""

from __future__ import annotations

import json
import time
from hashlib import sha256
from pathlib import Path

from coding_harness.runtime.envelope import build_envelope
from coding_harness.runtime.prompts import TOOL_SPECS
from coding_harness.runtime.tools import build_repo_map
from coding_harness.runtime.trace import TraceRecorder

from .models import Task
from .patch import parse_patch_paths


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def _patch_files(patch_text: str) -> list[dict]:
    stats: dict[str, dict] = {}
    current: str | None = None
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:].strip()
            stats[current] = {"path": current, "added": 0, "removed": 0}
        elif current is not None and line.startswith("+") and not line.startswith("+++"):
            stats[current]["added"] += 1
        elif current is not None and line.startswith("-") and not line.startswith("---"):
            stats[current]["removed"] += 1
    return list(stats.values())


def write_fake_trace(
    *,
    task: Task,
    agent: str,
    workspace: Path,
    patch_text: str,
    answer: str,
    trace_dir: Path,
    fs_snapshot: str,
    duration_ms: int,
) -> Path:
    started = time.monotonic()
    session_id = f"s_fake_{task.id}_{agent}"
    recorder = TraceRecorder(trace_dir, session_id)
    repo_map = build_repo_map(workspace)
    envelope, messages = build_envelope(
        session_id=session_id,
        turn=1,
        step=1,
        issue=task.issue,
        repo_map=repo_map,
        history=[],
        tool_results=[],
        directive="Fake agent run: produce the final state deterministically.",
        parent=None,
        window=32_768,
    )
    params = {
        "temperature": 0.0,
        "max_tokens": 1,
        "seed": 0,
        "tools_sha": _sha(TOOL_SPECS),
    }
    recorder.session_started(
        harness_version="0.1.0",
        harness_commit="uncommitted",
        model={"provider": "fake", "id": f"fake:{agent}", "params": params},
        workspace={
            "cwd": "/workspace/repo",
            "git_branch": "unknown",
            "git_commit": task.base_commit,
            "fs_snapshot_sha": fs_snapshot,
        },
        runtime={"python": "3.12", "os": "linux"},
        sandbox={"kind": "docker", "image": task.image},
    )
    recorder.turn_started(task.issue)
    recorder.state_transition("idle", "thinking", turn=1, step=0)
    recorder.context_assembled(envelope, messages, turn=1, step=1)
    recorder.model_request(
        envelope,
        provider="fake",
        model=f"fake:{agent}",
        params=params,
        messages_sha=_sha(
            json.dumps(
                messages, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
        ),
        turn=1,
        step=1,
    )
    recorder.model_response(
        envelope,
        provider="fake",
        model=f"fake:{agent}",
        response_id="fake_resp_1",
        finish_reason="stop",
        usage={"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0},
        latency_ms=0,
        raw='{"content": "fake agent", "tool_calls": []}',
        content_text=answer or f"fake agent: {agent}",
        tool_calls=[],
        turn=1,
        step=1,
    )
    if patch_text.strip():
        call_id = "call_1"
        recorder.tool_requested(
            call_id,
            "apply_patch",
            {"patch_sha": _sha(patch_text)},
            turn=1,
            step=1,
        )
        recorder.policy_decision(
            call_id,
            action="tool:apply_patch",
            risk_tier="write_workspace",
            turn=1,
            step=1,
        )
        recorder.tool_completed(
            call_id,
            name="apply_patch",
            status="ok",
            exit_code=0,
            duration_ms=0,
            stdout=f"applied {len(parse_patch_paths(patch_text))} file(s)",
            stderr="",
            truncated=False,
            turn=1,
            step=1,
        )
        recorder.fs_patch_applied(
            patch_text, _patch_files(patch_text), turn=1, step=1
        )
    recorder.state_transition("thinking", "done", turn=1, step=1)
    recorder.turn_ended("completed", answer or None, turn=1, step=1)
    recorder.session_ended(
        "completed",
        {
            "turns": 1,
            "steps": 1,
            "tool_calls": 1 if patch_text.strip() else 0,
            "tool_errors": 0,
            "tokens_in": 0,
            "tokens_out": 0,
            "cost_usd": 0.0,
            "wall_ms": max(duration_ms, int((time.monotonic() - started) * 1000)),
        },
    )
    recorder.close()
    return recorder.events_path