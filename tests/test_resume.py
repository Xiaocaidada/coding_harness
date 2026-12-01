import json
from pathlib import Path

from jsonschema import Draft202012Validator

from coding_harness.eval.loader import load_task
from coding_harness.runtime import loop as loop_module
from coding_harness.runtime.model import ModelConfig, ModelResult
from coding_harness.runtime.tools import ToolResult
from coding_harness.runtime.trace import TraceRecorder

ROOT = Path(__file__).resolve().parents[1]
TASK = load_task(ROOT / "tasks" / "py-bugfix-0007")
SCHEMA = json.loads(
    (ROOT / "docs" / "schemas" / "trace.schema.json").read_text(encoding="utf-8")
)


class FakeSandbox:
    def start_session(self, *, image: str, workspace: Path) -> str:
        return "container-1"

    def stop_session(self, container_id: str) -> None:
        return None


class FakeClient:
    def __init__(self, responses: list[ModelResult]) -> None:
        self.responses = responses

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResult:
        return self.responses.pop(0)


class FakeTools:
    calls: list[tuple[str, dict]] = []

    def __init__(self, workspace: Path, sandbox: FakeSandbox, container_id: str) -> None:
        self.workspace = workspace

    def execute(self, name: str, args: dict) -> ToolResult:
        FakeTools.calls.append((name, args))
        return ToolResult(
            name=name,
            ok=True,
            output="tool output",
            exit_code=0,
            duration_ms=1,
            risk_tier="read",
        )


def _model_result(content: str) -> ModelResult:
    return ModelResult(
        content=content,
        reasoning="",
        raw="{}",
        usage={"input_tokens": 10, "output_tokens": 5, "cached_tokens": 0},
        latency_ms=1,
        response_id="resp",
        finish_reason="stop",
    )


def test_run_baseline_resumes_from_checkpoint(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(loop_module, "DockerSandbox", FakeSandbox)
    monkeypatch.setattr(loop_module, "BaselineTools", FakeTools)
    monkeypatch.setattr(loop_module, "_git_info", lambda workspace: ("main", "abc123"))
    monkeypatch.setattr(loop_module, "fs_snapshot_sha", lambda workspace: "0" * 64)
    FakeTools.calls = []

    responses = [
        _model_result('{"tool": "read_file", "args": {"path": "a.txt"}}'),
        _model_result('{"final": "done"}'),
    ]
    monkeypatch.setattr(
        loop_module, "ChatClient", lambda config: FakeClient(responses)
    )

    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "a.txt").write_text("hello\n", encoding="utf-8")
    trace_dir = tmp_path / "trace"
    config = ModelConfig(base_url="http://example.invalid", model="fake")

    first = loop_module.run_baseline(
        TASK,
        workspace,
        trace_dir,
        config,
        FakeSandbox(),
        run_id="run-1",
        max_steps=1,
        context_window=8_192,
    )
    assert first.end_reason == "max_steps"
    assert first.steps == 1
    assert len(FakeTools.calls) == 1

    second = loop_module.run_baseline(
        TASK,
        workspace,
        trace_dir,
        config,
        FakeSandbox(),
        run_id="run-1",
        max_steps=3,
        context_window=8_192,
        resume=True,
    )
    assert second.end_reason == "completed"
    assert second.answer == "done"
    assert second.steps == 2
    assert len(FakeTools.calls) == 1

    events = [
        json.loads(line)
        for line in (trace_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
    types = {event["type"] for event in events}
    assert "checkpoint.loaded" in types
    assert "session.resumed" in types
    validator = Draft202012Validator(SCHEMA)
    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, (event["seq"], errors[0].message if errors else "")


def test_trace_recorder_append_is_used_for_resume(tmp_path: Path) -> None:
    trace_dir = tmp_path / "trace"
    recorder = TraceRecorder(trace_dir, "s_test")
    recorder.close()

    resumed = TraceRecorder(trace_dir, "s_test", append=True)
    resumed.checkpoint_loaded("cp", at_seq=1)
    resumed.close()

    events = [
        json.loads(line)
        for line in (trace_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert events[-1]["type"] == "checkpoint.loaded"
    assert events[-1]["seq"] == 1