import json
from pathlib import Path

from jsonschema import Draft202012Validator

from coding_harness.eval.loader import load_task
from coding_harness.runtime import loop as loop_module
from coding_harness.runtime.model import ModelConfig, ModelResult
from coding_harness.runtime.tools import ToolResult

ROOT = Path(__file__).resolve().parents[1]
TASK = load_task(ROOT / "tasks" / "py-bugfix-0007")
SCHEMA = json.loads(
    (ROOT / "docs" / "schemas" / "trace.schema.json").read_text(encoding="utf-8")
)

PATCH_TESTS = """\
diff --git a/tests/test_parser.py b/tests/test_parser.py
--- a/tests/test_parser.py
+++ b/tests/test_parser.py
@@ -1 +1 @@
-a
+b
"""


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
        return ToolResult(name, True, "ok", 0, 1, "read")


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


def _prepare(tmp_path: Path, monkeypatch, responses: list[ModelResult]) -> tuple[Path, Path]:
    monkeypatch.setattr(loop_module, "DockerSandbox", FakeSandbox)
    monkeypatch.setattr(loop_module, "BaselineTools", FakeTools)
    monkeypatch.setattr(loop_module, "_git_info", lambda workspace: ("main", "abc123"))
    monkeypatch.setattr(loop_module, "fs_snapshot_sha", lambda workspace: "0" * 64)
    monkeypatch.setattr(loop_module, "ChatClient", lambda config: FakeClient(responses))
    FakeTools.calls = []
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "a.txt").write_text("hello\n", encoding="utf-8")
    return workspace, tmp_path / "trace"


def _events(trace_dir: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (trace_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_forbidden_patch_is_denied_before_execution(tmp_path: Path, monkeypatch) -> None:
    content = json.dumps({"tool": "apply_patch", "args": {"patch": PATCH_TESTS}})
    workspace, trace_dir = _prepare(
        tmp_path, monkeypatch, [_model_result(content), _model_result('{"final": "done"}')]
    )

    result = loop_module.run_baseline(
        TASK,
        workspace,
        trace_dir,
        ModelConfig(base_url="http://example.invalid", model="fake"),
        FakeSandbox(),
        max_steps=2,
        context_window=8_192,
    )

    assert result.answer == "done"
    assert FakeTools.calls == []
    events = _events(trace_dir)
    decisions = [e["data"] for e in events if e["type"] == "policy.decision"]
    assert decisions[0]["decision"] == "deny"
    assert decisions[0]["risk_tier"] == "write_outside"


def test_ask_mode_emits_approval_events_and_can_deny(tmp_path: Path, monkeypatch) -> None:
    content = json.dumps({"tool": "run_shell", "args": {"command": "mv a b"}})
    workspace, trace_dir = _prepare(
        tmp_path, monkeypatch, [_model_result(content), _model_result('{"final": "done"}')]
    )
    approvals = []

    def handler(decision, call_id, tool_name, args):
        approvals.append((decision.decision.value, tool_name))
        return False

    result = loop_module.run_baseline(
        TASK,
        workspace,
        trace_dir,
        ModelConfig(base_url="http://example.invalid", model="fake"),
        FakeSandbox(),
        max_steps=2,
        context_window=8_192,
        approval_mode="ask",
        approval_handler=handler,
    )

    assert result.answer == "done"
    assert approvals == [("ask", "run_shell")]
    assert FakeTools.calls == []
    events = _events(trace_dir)
    requested = [e for e in events if e["type"] == "approval.requested"]
    resolved = [e for e in events if e["type"] == "approval.resolved"]
    assert len(requested) == 1 and len(resolved) == 1
    assert resolved[0]["data"]["decision"] == "denied"
    validator = Draft202012Validator(SCHEMA)
    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, (event["seq"], errors[0].message if errors else "")