"""Baseline agent loop: context -> model -> tool -> observe."""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from coding_harness import __version__
from coding_harness.eval.models import Task
from coding_harness.eval.sandbox import DockerSandbox
from coding_harness.eval.workspace import fs_snapshot_sha

from .envelope import build_envelope
from .guard import NoProgressGuard
from .model import ChatClient, ModelConfig
from .prompts import TOOL_SPECS
from .tools import TOOL_SCHEMAS, BaselineTools, build_repo_map
from .trace import TraceRecorder


@dataclass(frozen=True)
class BaselineResult:
    answer: str
    steps: int
    tool_calls: int
    tool_errors: int
    duplicate_calls: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    duration_ms: int
    end_reason: str
    trace_path: Path


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def parse_action(text: str) -> dict | None:
    stripped = text.strip()
    candidates = [stripped]
    for match in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.S):
        candidates.append(match)
    depth = 0
    start: int | None = None
    for index, char in enumerate(stripped):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(stripped[start : index + 1])
                start = None
    for candidate in reversed(candidates):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and ("tool" in parsed or "final" in parsed):
            return parsed
    return None


def unwrap_args(args: object) -> dict:
    if not isinstance(args, dict):
        return {}
    if len(args) == 1:
        key, value = next(iter(args.items()))
        if key in {"args", "arguments"} and isinstance(value, dict):
            return value
    return args


def _git_info(workspace: Path) -> tuple[str, str]:
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
    )
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
    )
    return (
        branch.stdout.strip() if branch.returncode == 0 else "unknown",
        commit.stdout.strip() if commit.returncode == 0 else "unknown",
    )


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


def run_baseline(
    task: Task,
    workspace: Path,
    trace_dir: Path,
    model_config: ModelConfig,
    sandbox: DockerSandbox,
    *,
    max_steps: int | None = None,
    context_window: int = 32_768,
) -> BaselineResult:
    started = time.monotonic()
    session_id = (
        "s_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_") + secrets.token_hex(2)
    )
    recorder = TraceRecorder(trace_dir, session_id)
    container_id = sandbox.start_session(image=task.image, workspace=workspace)
    tools = BaselineTools(workspace, sandbox, container_id)
    client = ChatClient(model_config)
    repo_map = build_repo_map(workspace)
    branch, commit = _git_info(workspace)

    history: list[dict] = []
    tool_results: list[dict] = []
    parent = None
    answer = ""
    end_reason = "max_steps"
    steps = 0
    tool_call_count = 0
    tool_errors = 0
    duplicate_calls = 0
    tokens_in = 0
    tokens_out = 0
    cost_usd = 0.0
    step_limit = max_steps or task.budget.max_steps

    params = {
        "temperature": model_config.temperature,
        "max_tokens": model_config.max_output_tokens,
        "seed": model_config.seed,
        "tools_sha": _sha(TOOL_SPECS),
    }

    recorder.session_started(
        harness_version=__version__,
        harness_commit="uncommitted",
        model={
            "provider": model_config.provider,
            "id": model_config.model,
            "params": params,
        },
        workspace={
            "cwd": "/workspace/repo",
            "git_branch": branch,
            "git_commit": commit,
            "fs_snapshot_sha": fs_snapshot_sha(workspace),
        },
        runtime={
            "python": platform.python_version(),
            "os": os.name,
        },
        sandbox={"kind": "docker", "image": task.image},
    )
    recorder.turn_started(task.issue)
    recorder.state_transition("idle", "thinking", turn=1, step=0)
    native = model_config.tool_mode == "native"
    guard = NoProgressGuard()

    try:
        for step in range(1, step_limit + 1):
            steps = step
            directive = (
                f"Step {step} of at most {step_limit}. "
                f"Token budget remaining: {max(0, task.budget.max_tokens - tokens_in - tokens_out)}. "
                "Respond with exactly one JSON object."
                + guard.directive_suffix()
            )
            envelope, messages = build_envelope(
                session_id=session_id,
                turn=1,
                step=step,
                issue=task.issue,
                repo_map=repo_map,
                history=history,
                tool_results=tool_results,
                directive=directive,
                parent=parent,
                window=context_window,
            )
            messages_sha = _sha(_canonical(messages))
            recorder.context_assembled(envelope, messages, turn=1, step=step)
            recorder.model_request(
                envelope,
                provider=model_config.provider,
                model=model_config.model,
                params=params,
                messages_sha=messages_sha,
                turn=1,
                step=step,
            )

            try:
                model_result = client.chat(
                    messages, tools=TOOL_SCHEMAS if native else None
                )
            except Exception as exc:  # noqa: BLE001
                end_reason = "error"
                answer = f"model error: {exc}"
                recorder.model_error(
                    code="model_request_failed",
                    message=str(exc),
                    retryable=True,
                    attempt=1,
                    provider=model_config.provider,
                    turn=1,
                    step=step,
                )
                break

            recorder.model_response(
                envelope,
                provider=model_config.provider,
                model=model_config.model,
                response_id=model_result.response_id or f"resp_{step}",
                finish_reason=model_result.finish_reason
                if model_result.finish_reason
                in {"stop", "length", "tool_calls", "content_filter", "error"}
                else "stop",
                usage=model_result.usage,
                latency_ms=model_result.latency_ms,
                raw=model_result.raw,
                content_text=model_result.content,
                tool_calls=model_result.tool_calls,
                turn=1,
                step=step,
            )
            tokens_in += model_result.usage["input_tokens"]
            tokens_out += model_result.usage["output_tokens"]

            if tokens_in + tokens_out > task.budget.max_tokens:
                end_reason = "budget_exhausted"
                answer = "token budget exhausted"
                recorder.state_transition("thinking", "done", turn=1, step=step)
                break

            calls: list[tuple[str, str, dict]] = []
            final_text: str | None = None
            if native:
                if model_result.tool_calls:
                    calls = [
                        (
                            call["call_id"],
                            call["name"],
                            unwrap_args(call["args"]),
                        )
                        for call in model_result.tool_calls
                    ]
                elif parse_action(model_result.content) is not None:
                    action = parse_action(model_result.content)
                    assert action is not None
                    if "final" in action:
                        final_text = str(action["final"])
                    else:
                        calls = [
                            (
                                f"call_{step}",
                                str(action.get("tool", "")),
                                unwrap_args(action.get("args") or {}),
                            )
                        ]
                elif model_result.content.strip():
                    final_text = model_result.content.strip()
                else:
                    history.append({"role": "assistant", "content": "(empty response)"})
                    tool_results.append(
                        {
                            "call_id": f"parse_{step}",
                            "tool": "parse",
                            "content": "Empty response. Call a tool or return a final answer.",
                            "ok": False,
                        }
                    )
                    recorder.state_transition("thinking", "observing", turn=1, step=step)
                    recorder.state_transition("observing", "thinking", turn=1, step=step)
                    continue
            else:
                action = parse_action(model_result.content)
                if action is None:
                    history.append(
                        {"role": "assistant", "content": model_result.content[:1_500]}
                    )
                    tool_results.append(
                        {
                            "call_id": f"parse_{step}",
                            "tool": "parse",
                            "content": (
                                "Invalid response. Return exactly one JSON object with "
                                "'tool' or 'final'. No prose, no markdown fences."
                            ),
                            "ok": False,
                        }
                    )
                    recorder.state_transition("thinking", "observing", turn=1, step=step)
                    recorder.state_transition("observing", "thinking", turn=1, step=step)
                    continue
                if "final" in action:
                    final_text = str(action["final"])
                else:
                    calls = [
                        (
                            f"call_{step}",
                            str(action.get("tool", "")),
                            unwrap_args(action.get("args") or {}),
                        )
                    ]

            if final_text is not None:
                answer = final_text
                end_reason = "completed"
                recorder.state_transition("thinking", "done", turn=1, step=step)
                break

            recorder.state_transition("thinking", "acting", turn=1, step=step)
            for call_id, tool_name, args in calls:
                recorder.tool_requested(call_id, tool_name, args, turn=1, step=step)
                recorder.policy_decision(
                    call_id,
                    action=f"tool:{tool_name}",
                    risk_tier="read"
                    if tool_name in {"read_file", "list_files", "grep"}
                    else ("write_workspace" if tool_name == "apply_patch" else "exec"),
                    turn=1,
                    step=step,
                )
                if guard.should_skip(tool_name, args):
                    duplicate_calls += 1
                    tool_call_count += 1
                    message = (
                        "Duplicate call skipped: "
                        f"{tool_name} was already called with the same arguments. "
                        "Choose a different action or return a final answer."
                    )
                    recorder.tool_completed(
                        call_id,
                        name=tool_name,
                        status="error",
                        exit_code=None,
                        duration_ms=0,
                        stdout=message,
                        stderr="",
                        truncated=False,
                        turn=1,
                        step=step,
                    )
                    history.append(
                        {
                            "role": "assistant",
                            "content": f"duplicate {tool_name} call skipped",
                        }
                    )
                    tool_results.append(
                        {
                            "call_id": call_id,
                            "tool": tool_name,
                            "content": message,
                            "ok": False,
                        }
                    )
                    continue

                tool_result = tools.execute(tool_name, args)
                tool_call_count += 1
                if not tool_result.ok:
                    tool_errors += 1
                recorder.tool_completed(
                    call_id,
                    name=tool_name,
                    status="ok" if tool_result.ok else "error",
                    exit_code=tool_result.exit_code,
                    duration_ms=tool_result.duration_ms,
                    stdout=tool_result.output,
                    stderr="",
                    truncated=len(tool_result.output) >= 8_000,
                    turn=1,
                    step=step,
                )
                if tool_name == "apply_patch" and tool_result.ok:
                    patch_text = str(args.get("patch", ""))
                    guard.note_patch()
                    recorder.fs_patch_applied(
                        patch_text, _patch_files(patch_text), turn=1, step=step
                    )
                if tool_name == "run_tests":
                    guard.note_tests(
                        tool_result.exit_code,
                        full_suite=not str(args.get("target", "")).strip(),
                    )

                if native:
                    history_entry = (
                        f"called {tool_name} with "
                        f"{json.dumps(args, ensure_ascii=False)[:800]}"
                    )
                else:
                    history_entry = model_result.content[:1_500]
                history.append({"role": "assistant", "content": history_entry})
                tool_results.append(
                    {
                        "call_id": call_id,
                        "tool": tool_name,
                        "content": f"exit={tool_result.exit_code}\n{tool_result.output}",
                        "ok": tool_result.ok,
                    }
                )
            recorder.budget_updated(
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=cost_usd,
                steps=step,
                remaining_tokens=task.budget.max_tokens - tokens_in - tokens_out,
                cap_tokens=task.budget.max_tokens,
                cap_cost_usd=task.budget.max_cost_usd,
                turn=1,
                step=step,
            )
            recorder.state_transition("acting", "observing", turn=1, step=step)
            recorder.state_transition("observing", "thinking", turn=1, step=step)
            parent = envelope
    finally:
        wall_ms = int((time.monotonic() - started) * 1000)
        recorder.turn_ended(
            end_reason if end_reason != "completed" else "completed",
            answer or None,
            turn=1,
            step=steps,
        )
        recorder.session_ended(
            end_reason if end_reason in {"completed", "budget_exhausted", "error"} else "completed",
            {
                "turns": 1,
                "steps": steps,
                "tool_calls": tool_call_count,
                "tool_errors": tool_errors,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cost_usd": cost_usd,
                "wall_ms": wall_ms,
            },
        )
        recorder.close()
        sandbox.stop_session(container_id)

    harness_dir = workspace / ".harness"
    harness_dir.mkdir(parents=True, exist_ok=True)
    (harness_dir / "answer.txt").write_text(answer, encoding="utf-8", newline="\n")

    return BaselineResult(
        answer=answer,
        steps=steps,
        tool_calls=tool_call_count,
        tool_errors=tool_errors,
        duplicate_calls=duplicate_calls,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        duration_ms=int((time.monotonic() - started) * 1000),
        end_reason=end_reason,
        trace_path=recorder.events_path,
    )