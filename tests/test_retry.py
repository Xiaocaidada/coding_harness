import io
import json
import urllib.error

import pytest

from coding_harness.runtime import model as model_module
from coding_harness.runtime.model import ChatClient, ModelConfig, ModelError


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def _payload() -> dict:
    return {
        "id": "resp_1",
        "choices": [
            {"message": {"content": '{"final": "done"}'}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "http://example.invalid", code, "error", hdrs=None, fp=io.BytesIO(b"{}")
    )


def _client() -> ChatClient:
    return ChatClient(
        ModelConfig(base_url="http://example.invalid", model="test-model")
    )


def test_retries_500_then_succeeds(monkeypatch) -> None:
    outcomes = [_http_error(500), _http_error(502), FakeResponse(_payload())]
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(1)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(model_module.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(model_module.time, "sleep", lambda seconds: None)

    result = _client().chat([{"role": "user", "content": "hi"}])

    assert result.content == '{"final": "done"}'
    assert len(calls) == 3


def test_non_retryable_4xx_fails_fast(monkeypatch) -> None:
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(1)
        raise _http_error(400)

    monkeypatch.setattr(model_module.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(model_module.time, "sleep", lambda seconds: None)

    with pytest.raises(ModelError) as exc_info:
        _client().chat([{"role": "user", "content": "hi"}])

    assert exc_info.value.retryable is False
    assert exc_info.value.status_code == 400
    assert len(calls) == 1


def test_429_exhausts_retries(monkeypatch) -> None:
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(1)
        raise _http_error(429)

    monkeypatch.setattr(model_module.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(model_module.time, "sleep", lambda seconds: None)

    with pytest.raises(ModelError) as exc_info:
        _client().chat([{"role": "user", "content": "hi"}])

    assert exc_info.value.retryable is True
    assert exc_info.value.status_code == 429
    assert len(calls) == 6