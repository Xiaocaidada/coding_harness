"""Minimal OpenAI-compatible chat client (non-streaming)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    model: str
    api_key: str | None = field(default=None, repr=False)
    temperature: float = 0.0
    max_output_tokens: int = 1_024
    seed: int | None = None
    no_think: bool = True
    provider: str = "openai-compatible"
    tool_mode: str = "text"
    request_interval: float = 0.0


@dataclass(frozen=True)
class ModelResult:
    content: str
    reasoning: str
    raw: str
    usage: dict
    latency_ms: int
    response_id: str
    finish_reason: str
    tool_calls: list[dict] = field(default_factory=list)
    cached_tokens_reported: bool = False


class ModelError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        attempt: int = 1,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.attempt = attempt


def _normalize_tool_calls(raw_calls: object) -> list[dict]:
    normalized: list[dict] = []
    if not isinstance(raw_calls, list):
        return normalized
    for index, call in enumerate(raw_calls, 1):
        function = call.get("function") or {}
        name = str(function.get("name") or "")
        arguments = function.get("arguments") or "{}"
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else arguments
        except json.JSONDecodeError:
            args = {"__raw__": str(arguments)[:2_000]}
        if not isinstance(args, dict):
            args = {"value": args}
        normalized.append(
            {
                "call_id": str(call.get("id") or f"call_{index}"),
                "name": name,
                "args": args,
            }
        )
    return normalized


class ChatClient:
    def __init__(self, config: ModelConfig) -> None:
        self.config = config
        self._last_request = 0.0

    def _payload(self, messages: list[dict], tools: list[dict] | None) -> dict:
        prepared = [dict(message) for message in messages]
        if self.config.no_think:
            for message in prepared:
                if message.get("role") == "system":
                    message["content"] = "/no_think\n" + message.get("content", "")
                    break
        payload: dict = {
            "model": self.config.model,
            "messages": prepared,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_output_tokens,
            "stream": False,
        }
        if self.config.seed is not None:
            payload["seed"] = self.config.seed
        if self.config.no_think:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if self.config.tool_mode == "native" and tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResult:
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        body = json.dumps(self._payload(messages, tools)).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        last_error: Exception | None = None
        for attempt in range(1, 7):
            if self.config.request_interval > 0:
                elapsed = time.monotonic() - self._last_request
                if elapsed < self.config.request_interval:
                    time.sleep(self.config.request_interval - elapsed)
            self._last_request = time.monotonic()
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            started = time.monotonic()
            try:
                with urllib.request.urlopen(request, timeout=300) as response:
                    raw_text = response.read().decode("utf-8")
                latency_ms = int((time.monotonic() - started) * 1000)
                return self._parse(raw_text, latency_ms)
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in {429, 500, 502, 503, 504}:
                    detail = exc.read().decode("utf-8", errors="replace")[:500]
                    raise ModelError(
                        f"HTTP {exc.code}: {detail}",
                        retryable=False,
                        status_code=exc.code,
                        attempt=attempt,
                    ) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
            if attempt < 6:
                is_rate_limit = (
                    isinstance(last_error, urllib.error.HTTPError)
                    and last_error.code == 429
                )
                time.sleep((5 if is_rate_limit else 2) * attempt)
        status_code = (
            last_error.code
            if isinstance(last_error, urllib.error.HTTPError)
            else None
        )
        raise ModelError(
            f"model request failed: {last_error}",
            retryable=True,
            status_code=status_code,
            attempt=6,
        )

    def _parse(self, raw_text: str, latency_ms: int) -> ModelResult:
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise ModelError(
                f"invalid JSON from model: {raw_text[:300]}", retryable=True
            ) from exc

        choices = payload.get("choices") or []
        if not choices:
            raise ModelError(
                f"model returned no choices: {raw_text[:300]}", retryable=True
            )
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        reasoning = message.get("reasoning_content") or ""

        usage_raw = payload.get("usage") or {}
        details = usage_raw.get("prompt_tokens_details") or {}
        cached_reported = (
            "cached_tokens" in details or "cached_tokens" in usage_raw
        )
        usage = {
            "input_tokens": int(usage_raw.get("prompt_tokens") or 0),
            "output_tokens": int(usage_raw.get("completion_tokens") or 0),
            "cached_tokens": int(
                details.get("cached_tokens")
                or usage_raw.get("cached_tokens")
                or 0
            ),
        }
        return ModelResult(
            content=content,
            reasoning=reasoning,
            raw=raw_text,
            usage=usage,
            latency_ms=latency_ms,
            response_id=str(payload.get("id") or ""),
            finish_reason=str(choice.get("finish_reason") or ""),
            tool_calls=_normalize_tool_calls(message.get("tool_calls")),
            cached_tokens_reported=cached_reported,
        )