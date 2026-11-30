"""Baseline agent loop: context -> model -> tool -> observe."""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import subprocess
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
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
from .policy import Decision, PolicyDecision, PolicyEngine
from .pricing import estimate_cost
from .prompts import TOOL_SPECS
from .retrieval import RepoIndex
from .state import CheckpointStore, SessionState
from .tokenizer import tokenizer_for
from .tools import TOOL_SCHEMAS, BaselineTools, ToolResult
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
    pricing_version: str
    duration_ms: int
    end_reason: str
    trace_path: Path
    estimated_input: int = 0
    actual_input: int = 0
    cached_tokens: int = 0
    expected_hit_tokens: int = 0
    cached_tokens_reported: bool = False
    truncated_results: int = 0
    tool_results: int = 0
    retrieved_files: int = 0
    retrieval_hits: int = 0
    compactions: int = 0
    tokenizer_id: str = ""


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
        encoding="utf-8",
        errors="replace",
    )
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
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
    run_id: str = "",
    max_steps: int | None = None,
    context_window: int = 32_768,
    resume: bool = False,
    harness_commit: str = "uncommitted",
    approval_mode: str = "full_auto",
    approval_handler: Callable[[PolicyDecision, str, str, dict], bool] | None = None,
) -> BaselineResult:
    started = time.monotonic()
    store = CheckpointStore(trace_dir / "session.db")
    repo_index = RepoIndex(workspace)
    loaded = store.load_latest() if resume else None
    resumed = loaded is not None
    if resumed:
        assert loaded is not None
        state = loaded.state
        if state.status == "completed":
            store.close()
            raise RuntimeError(f"session {state.session_id} is already completed")
        session_id = state.session_id
        history = list(state.history)
        tool_results = list(state.tool_results)
        parent = state.parent_envelope
        tokens_in = state.tokens_in
        tokens_out = state.tokens_out
        cost_usd = state.cost_usd
        pricing_version = state.pricing_version
        guard = NoProgressGuard.from_dict(state.guard_state)
        applied_patches = set(state.applied_patches) | store.applied_patches(session_id)
        repo_map = repo_index.repo_map()
        previous_container = state.container_id
        base_wall_ms = state.wall_ms
        start_step = state.step + 1
    else:
        session_id = (
            "s_"
            + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_")
            + secrets.token_hex(2)
        )
        history = []
        tool_results = []
        parent = None
        tokens_in = 0
        tokens_out = 0
        cost_usd = 0.0
        pricing_version = "unpriced"
        guard = NoProgressGuard()
        applied_patches = set()
        repo_map = repo_index.repo_map()
        previous_container = None
        base_wall_ms = 0
        start_step = 1

    recorder = TraceRecorder(trace_dir, session_id, append=resumed)
    if previous_container:
        sandbox.stop_session(previous_container)
    container_id = sandbox.start_session(image=task.image, workspace=workspace)
    tools = BaselineTools(workspace, sandbox, container_id)
    client = ChatClient(model_config)
    tokenizer = tokenizer_for(model_config.model, model_config.provider)
    policy = PolicyEngine(
        allowed_paths=task.grading.allowed_paths,
        forbidden_paths=task.grading.forbidden_paths,
        mode=approval_mode,
    )
    branch, commit = _git_info(workspace)

    answer = ""
    end_reason = "max_steps"
    remaining_wall_seconds = max(
        0.0, task.budget.wall_seconds - base_wall_ms / 1000
    )
    wall_deadline = started + remaining_wall_seconds
    steps = start_step - 1
    tool_call_count = 0
    tool_errors = 0
    duplicate_calls = 0
    estimated_input_total = 0
    actual_input_total = 0
    cached_tokens_total = 0
    expected_hit_tokens_total = 0
    cached_tokens_reported = False
    truncated_results = 0
    tool_result_total = 0
    retrieved_files_set: set[str] = set()
    read_paths: set[str] = set()
    compactions = 0
    step_limit = max_steps or task.budget.max_steps

    params = {
        "temperature": model_config.temperature,
        "max_tokens": model_config.max_output_tokens,
        "seed": model_config.seed,
        "tools_sha": _sha(TOOL_SPECS),
    }

    def save_checkpoint(status: str, at_step: int) -> None:
        snapshot = SessionState(
            session_id=session_id,
            task_id=task.id,
            run_id=run_id,
            step=at_step,
            history=history,
            tool_results=tool_results,
            parent_envelope=parent,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
            guard_state=guard.to_dict(),
            applied_patches=tuple(sorted(applied_patches)),
            repo_map=repo_map,
            container_id=container_id,
            status=status,
            last_seq=recorder.seq,
            pricing_version=pricing_version,
            wall_ms=base_wall_ms + int((time.monotonic() - started) * 1000),
        )
        checkpoint_id = store.save_checkpoint(snapshot)
        recorder.checkpoint_saved(
            checkpoint_id, snapshot.to_json(), at_seq=recorder.seq, step=at_step
        )

    def record_denied(call_id: str, tool_name: str, message: str, at_step: int) -> None:
        nonlocal tool_call_count, tool_errors
        tool_call_count += 1
        tool_errors += 1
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
            step=at_step,
        )
        history.append({"role": "assistant", "content": f"policy denied {tool_name}"})
        tool_results.append(
            {
                "call_id": call_id,
                "tool": tool_name,
                "content": message,
                "ok": False,
            }
        )

    if resumed:
        assert loaded is not None
        checkpoint_seq = loaded.state.last_seq or recorder.seq
        recorder.checkpoint_loaded(loaded.checkpoint_id, at_seq=checkpoint_seq)
        recorder.session_resumed(loaded.checkpoint_id, from_seq=checkpoint_seq)
        recorder.state_transition("idle", "thinking", turn=1, step=0)
    else:
        recorder.session_started(
            harness_version=__version__,
            harness_commit=harness_commit,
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
        save_checkpoint("running", 0)
    native = model_config.tool_mode == "native"

    try:
        for step in range(start_step, step_limit + 1):
            steps = step
            if time.monotonic() >= wall_deadline:
                end_reason = "budget_exhausted"
                answer = "wall clock budget exhausted"
                recorder.state_transition("thinking", "done", turn=1, step=step)
                break
            directive = (
                f"Step {step} of at most {step_limit}. "
                f"Token budget remaining: {max(0, task.budget.max_tokens - tokens_in - tokens_out)}. "
                "Respond with exactly one JSON object."
                + guard.directive_suffix()
            )
            retrieval_query = task.issue + "\n" + "\n".join(
                str(entry.get("content", ""))[-1_000:]
                for entry in tool_results[-3:]
            )
            retrieved_items = repo_index.search(retrieval_query, top_k=12)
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
                tokenizer=tokenizer,
                retrieved=retrieved_items,
                compaction=True,
            )
            estimated_input_total += envelope["accounting"]["estimated_input"]
            expected_hit_tokens_total += envelope["cache"]["expected_hit_tokens"]
            compactions += sum(
                1 for warning in envelope["warnings"] if "compact" in warning.lower()
            )
            for section in envelope["sections"]:
                if section["name"] != "retrieved":
                    continue
                for item in section["items"]:
                    path = item.get("meta", {}).get("path")
                    if path:
                        retrieved_files_set.add(str(path))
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
                    retryable=bool(getattr(exc, "retryable", True)),
                    attempt=int(getattr(exc, "attempt", 1)),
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
            actual_input_total += model_result.usage["input_tokens"]
            tokenizer.observe(
                envelope["accounting"]["estimated_input"],
                model_result.usage["input_tokens"],
            )
            cached_tokens_total += model_result.usage["cached_tokens"]
            cached_tokens_reported = (
                cached_tokens_reported or model_result.cached_tokens_reported
            )
            cost_delta, cost_version = estimate_cost(
                model=model_config.model,
                provider=model_config.provider,
                input_tokens=model_result.usage["input_tokens"],
                output_tokens=model_result.usage["output_tokens"],
            )
            cost_usd += cost_delta
            if cost_version != "unpriced":
                pricing_version = cost_version

            if tokens_in + tokens_out > task.budget.max_tokens:
                end_reason = "budget_exhausted"
                answer = "token budget exhausted"
                recorder.state_transition("thinking", "done", turn=1, step=step)
                break
            if cost_usd > task.budget.max_cost_usd:
                end_reason = "budget_exhausted"
                answer = "cost budget exhausted"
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

            if time.monotonic() >= wall_deadline:
                end_reason = "budget_exhausted"
                answer = "wall clock budget exhausted"
                recorder.state_transition("thinking", "done", turn=1, step=step)
                break

            recorder.state_transition("thinking", "acting", turn=1, step=step)
            for call_id, tool_name, args in calls:
                signature = NoProgressGuard.signature(tool_name, args)
                cached = store.get_tool_result(
                    session_id=session_id, call_id=call_id, step=step
                )
                if cached is None:
                    cached = store.get_tool_result(
                        session_id=session_id, signature=signature, step=step
                    )
                if cached is not None:
                    tool_result = ToolResult(**cached)
                    tool_call_count += 1
                    tool_result_total += 1
                    if len(tool_result.output) >= 8_000:
                        truncated_results += 1
                    if tool_name == "read_file":
                        read_paths.add(str(args.get("path", "")))
                    if not tool_result.ok:
                        tool_errors += 1
                    if tool_name == "apply_patch" and tool_result.ok:
                        patch_text = str(args.get("patch", ""))
                        if patch_text:
                            patch_sha = _sha(patch_text)
                            applied_patches.add(patch_sha)
                            store.record_patch(
                                session_id=session_id, patch_sha=patch_sha
                            )
                            guard.note_patch()
                    history.append(
                        {
                            "role": "assistant",
                            "content": f"reused completed {tool_name} call from checkpoint",
                        }
                    )
                    tool_results.append(
                        {
                            "call_id": call_id,
                            "tool": tool_name,
                            "content": f"exit={tool_result.exit_code}\n{tool_result.output}",
                            "ok": tool_result.ok,
                        }
                    )
                    continue

                recorder.tool_requested(call_id, tool_name, args, turn=1, step=step)
                policy_decision = policy.decide(tool_name, args)
                recorder.policy_decision(
                    call_id,
                    action=f"tool:{tool_name}",
                    risk_tier=policy_decision.risk_tier,
                    decision=policy_decision.decision.value,
                    rule_id=policy_decision.rule_id,
                    reason=policy_decision.reason,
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

                if policy_decision.decision is Decision.DENY:
                    record_denied(
                        call_id,
                        tool_name,
                        f"Policy denied {tool_name}: {policy_decision.reason}",
                        step,
                    )
                    continue

                if policy_decision.decision is Decision.ASK:
                    approval_id = f"ap_{step}_{call_id}"
                    diff_blob = (
                        recorder.blob(str(args.get("patch", "")))
                        if tool_name == "apply_patch" and args.get("patch")
                        else None
                    )
                    recorder.approval_requested(
                        approval_id,
                        call_id=call_id,
                        risk_tier=policy_decision.risk_tier,
                        summary=f"{tool_name}: {policy_decision.reason}",
                        diff_blob=diff_blob,
                        turn=1,
                        step=step,
                    )
                    approval_started = time.monotonic()
                    approved = (
                        approval_handler(policy_decision, call_id, tool_name, args)
                        if approval_handler is not None
                        else False
                    )
                    recorder.approval_resolved(
                        approval_id,
                        decision="approved" if approved else "denied",
                        latency_ms=int((time.monotonic() - approval_started) * 1000),
                        turn=1,
                        step=step,
                    )
                    if not approved:
                        record_denied(
                            call_id,
                            tool_name,
                            f"Approval denied for {tool_name}",
                            step,
                        )
                        continue

                patch_text = (
                    str(args.get("patch", "")) if tool_name == "apply_patch" else ""
                )
                patch_sha = _sha(patch_text) if patch_text else ""
                if tool_name == "apply_patch" and patch_sha in applied_patches:
                    tool_result = ToolResult(
                        name="apply_patch",
                        ok=True,
                        output="patch already applied before resume",
                        exit_code=0,
                        duration_ms=0,
                        risk_tier="write_workspace",
                    )
                else:
                    tool_result = tools.execute(tool_name, args)
                tool_call_count += 1
                tool_result_total += 1
                if len(tool_result.output) >= 8_000:
                    truncated_results += 1
                if tool_name == "read_file":
                    read_paths.add(str(args.get("path", "")))
                if not tool_result.ok:
                    tool_errors += 1
                store.record_tool_call(
                    session_id=session_id,
                    call_id=call_id,
                    step=step,
                    name=tool_name,
                    signature=signature,
                    status="completed",
                    result=asdict(tool_result),
                )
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
                if tool_name == "apply_patch" and tool_result.ok and patch_sha:
                    applied_patches.add(patch_sha)
                    store.record_patch(session_id=session_id, patch_sha=patch_sha)
                    guard.note_patch()
                    repo_index.refresh()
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
            save_checkpoint("running", step)
    finally:
        final_status = (
            "completed"
            if end_reason == "completed"
            else ("budget_exhausted" if end_reason == "budget_exhausted" else "failed")
        )
        save_checkpoint(final_status, steps)
        store.set_status(session_id, final_status)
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
        store.close()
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
        pricing_version=pricing_version,
        duration_ms=int((time.monotonic() - started) * 1000),
        end_reason=end_reason,
        trace_path=recorder.events_path,
        estimated_input=estimated_input_total,
        actual_input=actual_input_total,
        cached_tokens=cached_tokens_total,
        expected_hit_tokens=expected_hit_tokens_total,
        cached_tokens_reported=cached_tokens_reported,
        truncated_results=truncated_results,
        tool_results=tool_result_total,
        retrieved_files=len(retrieved_files_set),
        retrieval_hits=len(retrieved_files_set & read_paths),
        compactions=compactions,
        tokenizer_id=tokenizer.tokenizer_id,
    )