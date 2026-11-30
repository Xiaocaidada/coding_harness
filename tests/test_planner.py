import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from coding_harness.eval.loader import load_task
from coding_harness.runtime.model import ModelConfig, ModelResult
from coding_harness.runtime.planner import (
    PlannerConfig,
    PlanValidationError,
    run_planner,
    validate_plan,
)
from coding_harness.runtime.trace import TraceRecorder

ROOT = Path(__file__).resolve().parents[1]
TASK = load_task(ROOT / "tasks" / "py-bugfix-0007")
TRACE_SCHEMA = json.loads(
    (ROOT / "docs" / "schemas" / "trace.schema.json").read_text(
        encoding="utf-8"
    )
)

VALID_PLAN = {
    "summary": "Fix the parser and verify it.",
    "steps": [
        {
            "id": 1,
            "action": "Update the parser branch.",
            "files": ["src/parser.py"],
            "verify": "python -m pytest -q tests/test_parser.py",
        }
    ],
    "risks": ["Keep existing behavior stable."],
}


class FakeClient:
    def __init__(self, responses: list[ModelResult | Exception]) -> None:
        self.responses = responses

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResult:
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _result(
    content: str, *, input_tokens: int = 10, output_tokens: int = 5
) -> ModelResult:
    return ModelResult(
        content=content,
        reasoning="",
        raw="{}",
        usage={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": 0,
        },
        latency_ms=1,
        response_id="resp",
        finish_reason="stop",
    )


def _workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "repo"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "parser.py").write_text(
        "def parse(value):\n    return value\n", encoding="utf-8"
    )
    return workspace


def _config(**overrides) -> ModelConfig:
    return ModelConfig(
        base_url="http://example.invalid",
        model="test-model",
        **overrides,
    )


def test_validate_plan_accepts_valid_plan() -> None:
    assert validate_plan(VALID_PLAN) is VALID_PLAN


@pytest.mark.parametrize(
    "mutate",
    [
        lambda plan: plan.pop("risks"),
        lambda plan: plan["steps"][0].update(files=["/etc/passwd"]),
        lambda plan: plan["steps"][0].update(extra="x"),
        lambda plan: plan.update(steps=[]),
    ],
)
def test_validate_plan_rejects_invalid_plans(mutate) -> None:
    plan = json.loads(json.dumps(VALID_PLAN))
    mutate(plan)

    with pytest.raises(PlanValidationError):
        validate_plan(plan)


def test_run_planner_valid_plan_and_trace(tmp_path: Path) -> None:
    recorder = TraceRecorder(tmp_path / "trace", "s_planner")
    result = run_planner(
        TASK,
        _workspace(tmp_path),
        _config(),
        client=FakeClient([_result(json.dumps(VALID_PLAN))]),
        trace=recorder,
    )
    recorder.close()

    assert result.valid is True
    assert result.fallback is False
    assert result.status == "ok"
    assert result.plan == VALID_PLAN
    assert len(result.plan_sha) == 64
    assert result.tokens_in == 10
    assert result.tokens_out == 5
    assert result.attempts == 1

    events = [
        json.loads(line)
        for line in (tmp_path / "trace" / "events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert [event["type"] for event in events] == [
        "subagent.started",
        "plan.created",
        "subagent.ended",
    ]
    assert events[1]["data"]["plan_sha"] == result.plan_sha
    validator = Draft202012Validator(TRACE_SCHEMA)
    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, (event["seq"], errors[0].message if errors else "")


def test_run_planner_retries_invalid_json_then_succeeds(
    tmp_path: Path,
) -> None:
    result = run_planner(
        TASK,
        _workspace(tmp_path),
        _config(),
        client=FakeClient(
            [
                _result("not json"),
                _result(json.dumps(VALID_PLAN)),
            ]
        ),
    )

    assert result.valid is True
    assert result.attempts == 2


def test_run_planner_falls_back_after_invalid_outputs(
    tmp_path: Path,
) -> None:
    recorder = TraceRecorder(tmp_path / "trace", "s_planner")
    result = run_planner(
        TASK,
        _workspace(tmp_path),
        _config(),
        client=FakeClient([_result("not json"), _result("still not json")]),
        trace=recorder,
    )
    recorder.close()

    assert result.valid is False
    assert result.fallback is True
    assert result.status == "fallback"
    assert result.plan is None
    assert result.attempts == 2
    assert "no JSON object" in result.error

    events = [
        json.loads(line)
        for line in (tmp_path / "trace" / "events.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert [event["type"] for event in events] == [
        "subagent.started",
        "subagent.ended",
    ]
    assert events[-1]["data"]["fallback"] is True


def test_run_planner_token_budget_falls_back(tmp_path: Path) -> None:
    result = run_planner(
        TASK,
        _workspace(tmp_path),
        _config(),
        config=PlannerConfig(token_budget=5),
        client=FakeClient([_result(json.dumps(VALID_PLAN))]),
    )

    assert result.valid is False
    assert result.fallback is True
    assert "token budget" in result.error


def test_run_planner_wall_budget_falls_back_before_call(
    tmp_path: Path,
) -> None:
    result = run_planner(
        TASK,
        _workspace(tmp_path),
        _config(),
        config=PlannerConfig(wall_budget_ms=0),
        client=FakeClient([]),
    )

    assert result.fallback is True
    assert result.attempts == 0
    assert "wall budget" in result.error


def test_run_planner_client_error_falls_back(tmp_path: Path) -> None:
    result = run_planner(
        TASK,
        _workspace(tmp_path),
        _config(),
        client=FakeClient([RuntimeError("model down")]),
    )

    assert result.fallback is True
    assert result.status == "error"
    assert "RuntimeError: model down" in result.error