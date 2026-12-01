"""Tool-call dispatch: policy, approval, execution, and result accounting."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict

from coding_harness.eval.models import Task

from .actions import _patch_files, _sha
from .guard import NoProgressGuard
from .policy import Decision, PolicyDecision, PolicyEngine
from .retrieval import RepoIndex
from .state import CheckpointStore
from .tool_policy import approve, record_denied, skip_duplicate
from .tool_registry import ToolResult
from .tool_state import DispatchOutcome, DispatchState
from .trace import TraceRecorder

LARGE_OUTPUT_CHARS = 8_000


class ToolDispatcher:
    def __init__(
        self,
        *,
        task: Task,
        session_id: str,
        store: CheckpointStore,
        tools,
        policy: PolicyEngine,
        guard: NoProgressGuard,
        recorder: TraceRecorder,
        history: list[dict],
        tool_results: list[dict],
        state: DispatchState,
        repo_index: RepoIndex,
        approval_handler: Callable[
            [PolicyDecision, str, str, dict], bool
        ]
        | None,
        native: bool,
        model_content: str,
        stop_requested: Callable[[], bool],
        stop_reason: Callable[[], str],
        stop_answer: Callable[[], str],
    ) -> None:
        self.task = task
        self.session_id = session_id
        self.store = store
        self.tools = tools
        self.policy = policy
        self.guard = guard
        self.recorder = recorder
        self.history = history
        self.tool_results = tool_results
        self.state = state
        self.repo_index = repo_index
        self.approval_handler = approval_handler
        self.native = native
        self.model_content = model_content
        self.stop_requested = stop_requested
        self.stop_reason = stop_reason
        self.stop_answer = stop_answer

    def dispatch(
        self,
        calls: list[tuple[str, str, dict]],
        step: int,
    ) -> DispatchOutcome:
        for call_id, tool_name, args in calls:
            if self.stop_requested():
                return DispatchOutcome(
                    True, self.stop_reason(), self.stop_answer()
                )
            self._dispatch_one(call_id, tool_name, args, step)
        if self.stop_requested():
            return DispatchOutcome(
                True, self.stop_reason(), self.stop_answer()
            )
        return DispatchOutcome(False)

    def _dispatch_one(
        self, call_id: str, tool_name: str, args: dict, step: int
    ) -> None:
        signature = NoProgressGuard.signature(tool_name, args)
        cached = self.store.get_tool_result(
            session_id=self.session_id, call_id=call_id, step=step
        )
        if cached is None:
            cached = self.store.get_tool_result(
                session_id=self.session_id, signature=signature, step=step
            )
        if cached is not None:
            self._reuse_cached(call_id, tool_name, args, step, cached)
            return

        self.recorder.tool_requested(
            call_id, tool_name, args, turn=1, step=step
        )
        policy_decision = self.policy.decide(tool_name, args)
        self.recorder.policy_decision(
            call_id,
            action=f"tool:{tool_name}",
            risk_tier=policy_decision.risk_tier,
            decision=policy_decision.decision.value,
            rule_id=policy_decision.rule_id,
            reason=policy_decision.reason,
            turn=1,
            step=step,
        )
        if self.guard.should_skip(tool_name, args):
            skip_duplicate(
                recorder=self.recorder,
                state=self.state,
                history=self.history,
                tool_results=self.tool_results,
                call_id=call_id,
                tool_name=tool_name,
                step=step,
            )
            return
        if policy_decision.decision is Decision.DENY:
            record_denied(
                recorder=self.recorder,
                state=self.state,
                history=self.history,
                tool_results=self.tool_results,
                call_id=call_id,
                tool_name=tool_name,
                message=f"Policy denied {tool_name}: {policy_decision.reason}",
                step=step,
            )
            return
        if policy_decision.decision is Decision.ASK and not approve(
            recorder=self.recorder,
            approval_handler=self.approval_handler,
            policy_decision=policy_decision,
            call_id=call_id,
            tool_name=tool_name,
            args=args,
            step=step,
        ):
            record_denied(
                recorder=self.recorder,
                state=self.state,
                history=self.history,
                tool_results=self.tool_results,
                call_id=call_id,
                tool_name=tool_name,
                message=f"Approval denied for {tool_name}",
                step=step,
            )
            return

        patch_text = (
            str(args.get("patch", "")) if tool_name == "apply_patch" else ""
        )
        patch_sha = _sha(patch_text) if patch_text else ""
        if tool_name == "apply_patch" and patch_sha in self.state.applied_patches:
            tool_result = ToolResult(
                name="apply_patch",
                ok=True,
                output="patch already applied before resume",
                exit_code=0,
                duration_ms=0,
                risk_tier="write_workspace",
            )
        else:
            tool_result = self.tools.execute(tool_name, args)
        self._record_execution(
            call_id,
            tool_name,
            args,
            step,
            signature,
            patch_text,
            patch_sha,
            tool_result,
        )

    def _reuse_cached(
        self,
        call_id: str,
        tool_name: str,
        args: dict,
        step: int,
        cached: dict,
    ) -> None:
        tool_result = ToolResult(**cached)
        self.state.tool_calls += 1
        self.state.tool_result_total += 1
        if len(tool_result.output) >= LARGE_OUTPUT_CHARS:
            self.state.truncated_results += 1
        if tool_name == "read_file":
            self.state.read_paths.add(str(args.get("path", "")))
        if not tool_result.ok:
            self.state.tool_errors += 1
        if tool_name == "apply_patch" and tool_result.ok:
            patch_text = str(args.get("patch", ""))
            if patch_text:
                patch_sha = _sha(patch_text)
                self.state.applied_patches.add(patch_sha)
                self.store.record_patch(
                    session_id=self.session_id, patch_sha=patch_sha
                )
                self.guard.note_patch()
        self.history.append(
            {
                "role": "assistant",
                "content": f"reused completed {tool_name} call from checkpoint",
            }
        )
        self.tool_results.append(
            {
                "call_id": call_id,
                "tool": tool_name,
                "content": f"exit={tool_result.exit_code}\n{tool_result.output}",
                "ok": tool_result.ok,
            }
        )

    def _record_execution(
        self,
        call_id: str,
        tool_name: str,
        args: dict,
        step: int,
        signature: str,
        patch_text: str,
        patch_sha: str,
        tool_result: ToolResult,
    ) -> None:
        self.state.tool_calls += 1
        self.state.tool_result_total += 1
        if len(tool_result.output) >= LARGE_OUTPUT_CHARS:
            self.state.truncated_results += 1
        if tool_name == "read_file":
            self.state.read_paths.add(str(args.get("path", "")))
        if not tool_result.ok:
            self.state.tool_errors += 1
        self.store.record_tool_call(
            session_id=self.session_id,
            call_id=call_id,
            step=step,
            name=tool_name,
            signature=signature,
            status="completed",
            result=asdict(tool_result),
        )
        self.recorder.tool_completed(
            call_id,
            name=tool_name,
            status="ok" if tool_result.ok else "error",
            exit_code=tool_result.exit_code,
            duration_ms=tool_result.duration_ms,
            stdout=tool_result.output,
            stderr="",
            truncated=len(tool_result.output) >= LARGE_OUTPUT_CHARS,
            turn=1,
            step=step,
        )
        if tool_name == "apply_patch" and tool_result.ok and patch_sha:
            self.state.applied_patches.add(patch_sha)
            self.store.record_patch(
                session_id=self.session_id, patch_sha=patch_sha
            )
            self.guard.note_patch()
            self.repo_index.refresh()
            self.recorder.fs_patch_applied(
                patch_text, _patch_files(patch_text), turn=1, step=step
            )
        if tool_name == "run_tests":
            self.guard.note_tests(
                tool_result.exit_code,
                full_suite=not str(args.get("target", "")).strip(),
            )
        if self.native:
            history_entry = (
                f"called {tool_name} with "
                f"{json.dumps(args, ensure_ascii=False)[:800]}"
            )
        else:
            history_entry = self.model_content[:1_500]
        self.history.append({"role": "assistant", "content": history_entry})
        self.tool_results.append(
            {
                "call_id": call_id,
                "tool": tool_name,
                "content": f"exit={tool_result.exit_code}\n{tool_result.output}",
                "ok": tool_result.ok,
            }
        )