"""Single model-step helpers: response tracing, usage, parse feedback."""

from __future__ import annotations

from dataclasses import dataclass

from .actions import ActionParse
from .model import ModelConfig, ModelResult
from .pricing import estimate_cost
from .tokenizer import Tokenizer
from .trace import TraceRecorder


@dataclass(frozen=True)
class UsageDelta:
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    cached_tokens_reported: bool
    cost_usd: float
    pricing_version: str


def record_model_response(
    recorder: TraceRecorder,
    envelope: dict,
    model_config: ModelConfig,
    model_result: ModelResult,
    step: int,
) -> None:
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


def usage_delta(
    model_result: ModelResult,
    envelope: dict,
    tokenizer: Tokenizer,
    *,
    model: str,
    provider: str,
    cost_estimator=estimate_cost,
) -> UsageDelta:
    input_tokens = int(model_result.usage["input_tokens"])
    output_tokens = int(model_result.usage["output_tokens"])
    tokenizer.observe(
        envelope["accounting"]["estimated_input"],
        input_tokens,
    )
    cost_usd, cost_version = cost_estimator(
        model=model,
        provider=provider,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    return UsageDelta(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=int(model_result.usage.get("cached_tokens", 0) or 0),
        cached_tokens_reported=model_result.cached_tokens_reported,
        cost_usd=cost_usd,
        pricing_version=cost_version,
    )


def append_parse_feedback(
    parsed: ActionParse,
    content: str,
    step: int,
    history: list[dict],
    tool_results: list[dict],
    recorder: TraceRecorder,
) -> bool:
    if parsed.empty:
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
        return True
    if parsed.invalid:
        history.append({"role": "assistant", "content": content[:1_500]})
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
        return True
    return False