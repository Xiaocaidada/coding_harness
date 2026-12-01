"""The per-step agent loop over a prepared session runtime."""

from __future__ import annotations

import time
from dataclasses import dataclass

from .actions import _canonical, _sha, parse_model_output
from .context_step import build_step_context
from .session_finalize import finalize
from .session_setup import (
    SessionRuntime,
    requested_stop_reason,
    save_checkpoint,
    stop_answer,
    stop_requested,
)
from .step import (
    append_parse_feedback,
    record_model_response,
    usage_delta,
)
from .tool_dispatch import ToolDispatcher


@dataclass(frozen=True)
class LoopOutcome:
    end_reason: str
    answer: str
    steps: int
    estimated_input: int
    actual_input: int
    cached_tokens: int
    expected_hit_tokens: int
    cached_tokens_reported: bool
    compactions: int


def run_loop(
    runtime: SessionRuntime,
    *,
    native: bool,
    cost_estimator,
) -> LoopOutcome:
    answer = ""
    end_reason = "max_steps"
    steps = runtime.start_step - 1
    estimated_input_total = 0
    actual_input_total = 0
    cached_tokens_total = 0
    expected_hit_tokens_total = 0
    cached_tokens_reported = False
    compactions = 0

    try:
        for step in range(runtime.start_step, runtime.step_limit + 1):
            steps = step
            if stop_requested(runtime):
                end_reason = requested_stop_reason(runtime)
                answer = stop_answer(runtime)
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break
            if time.monotonic() >= runtime.wall_deadline:
                end_reason = "budget_exhausted"
                answer = "wall clock budget exhausted"
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break

            step_context = build_step_context(
                task=runtime.task,
                session_id=runtime.session_id,
                step=step,
                step_limit=runtime.step_limit,
                tokens_in=runtime.tokens_in,
                tokens_out=runtime.tokens_out,
                guard=runtime.guard,
                repo_index=runtime.repo_index,
                repo_map=runtime.repo_map,
                history=runtime.history,
                tool_results=runtime.tool_results,
                parent=runtime.parent,
                context_window=runtime.context_window,
                tokenizer=runtime.tokenizer,
                tool_text=runtime.tool_text,
                plan=runtime.plan,
            )
            envelope = step_context.envelope
            estimated_input_total += step_context.estimated_input
            expected_hit_tokens_total += step_context.expected_hit_tokens
            compactions += step_context.compactions
            runtime.dispatch_state.retrieved_files.update(
                step_context.retrieved_paths
            )
            messages_sha = _sha(_canonical(step_context.messages))
            runtime.recorder.context_assembled(
                envelope, step_context.messages, turn=1, step=step
            )
            runtime.recorder.model_request(
                envelope,
                provider=runtime.model_config.provider,
                model=runtime.model_config.model,
                params=runtime.params,
                messages_sha=messages_sha,
                turn=1,
                step=step,
            )

            try:
                model_result = runtime.client.chat(
                    step_context.messages,
                    tools=runtime.native_tools if native else None,
                )
            except Exception as exc:  # noqa: BLE001
                end_reason = "error"
                answer = f"model error: {exc}"
                runtime.recorder.model_error(
                    code="model_request_failed",
                    message=str(exc),
                    retryable=bool(getattr(exc, "retryable", True)),
                    attempt=int(getattr(exc, "attempt", 1)),
                    provider=runtime.model_config.provider,
                    turn=1,
                    step=step,
                )
                break

            record_model_response(
                runtime.recorder,
                envelope,
                runtime.model_config,
                model_result,
                step,
            )
            usage = usage_delta(
                model_result,
                envelope,
                runtime.tokenizer,
                model=runtime.model_config.model,
                provider=runtime.model_config.provider,
                cost_estimator=cost_estimator,
            )
            runtime.tokens_in += usage.input_tokens
            runtime.tokens_out += usage.output_tokens
            actual_input_total += usage.input_tokens
            cached_tokens_total += usage.cached_tokens
            cached_tokens_reported = (
                cached_tokens_reported or usage.cached_tokens_reported
            )
            runtime.cost_usd += usage.cost_usd
            if usage.pricing_version != "unpriced":
                runtime.pricing_version = usage.pricing_version

            if stop_requested(runtime):
                end_reason = requested_stop_reason(runtime)
                answer = stop_answer(runtime)
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break
            if (
                runtime.tokens_in + runtime.tokens_out
                > runtime.task.budget.max_tokens
            ):
                end_reason = "budget_exhausted"
                answer = "token budget exhausted"
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break
            if runtime.cost_usd > runtime.task.budget.max_cost_usd:
                end_reason = "budget_exhausted"
                answer = "cost budget exhausted"
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break

            parsed = parse_model_output(
                model_result.content, native, model_result.tool_calls, step
            )
            if append_parse_feedback(
                parsed,
                model_result.content,
                step,
                runtime.history,
                runtime.tool_results,
                runtime.recorder,
            ):
                continue

            calls = list(parsed.calls)
            final_text = parsed.final_text
            if final_text is not None:
                answer = final_text
                end_reason = "completed"
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break
            if time.monotonic() >= runtime.wall_deadline:
                end_reason = "budget_exhausted"
                answer = "wall clock budget exhausted"
                runtime.recorder.state_transition(
                    "thinking", "done", turn=1, step=step
                )
                break

            runtime.recorder.state_transition(
                "thinking", "acting", turn=1, step=step
            )
            dispatcher = ToolDispatcher(
                task=runtime.task,
                session_id=runtime.session_id,
                store=runtime.store,
                tools=runtime.tools,
                policy=runtime.policy,
                guard=runtime.guard,
                recorder=runtime.recorder,
                history=runtime.history,
                tool_results=runtime.tool_results,
                state=runtime.dispatch_state,
                repo_index=runtime.repo_index,
                approval_handler=runtime.approval_handler,
                native=native,
                model_content=model_result.content,
                stop_requested=lambda: stop_requested(runtime),
                stop_reason=lambda: requested_stop_reason(runtime),
                stop_answer=lambda: stop_answer(runtime),
            )
            outcome = dispatcher.dispatch(calls, step)
            if outcome.stopped:
                end_reason = outcome.reason
                answer = outcome.answer
                runtime.recorder.state_transition(
                    "acting", "done", turn=1, step=step
                )
                break

            runtime.recorder.budget_updated(
                tokens_in=runtime.tokens_in,
                tokens_out=runtime.tokens_out,
                cost_usd=runtime.cost_usd,
                steps=step,
                remaining_tokens=(
                    runtime.task.budget.max_tokens
                    - runtime.tokens_in
                    - runtime.tokens_out
                ),
                cap_tokens=runtime.task.budget.max_tokens,
                cap_cost_usd=runtime.task.budget.max_cost_usd,
                turn=1,
                step=step,
            )
            runtime.recorder.state_transition(
                "acting", "observing", turn=1, step=step
            )
            runtime.recorder.state_transition(
                "observing", "thinking", turn=1, step=step
            )
            runtime.parent = envelope
            save_checkpoint(runtime, "running", step)
    finally:
        end_reason, answer = finalize(
            runtime, end_reason, answer, steps
        )

    return LoopOutcome(
        end_reason=end_reason,
        answer=answer,
        steps=steps,
        estimated_input=estimated_input_total,
        actual_input=actual_input_total,
        cached_tokens=cached_tokens_total,
        expected_hit_tokens=expected_hit_tokens_total,
        cached_tokens_reported=cached_tokens_reported,
        compactions=compactions,
    )