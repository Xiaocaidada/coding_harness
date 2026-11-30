from dataclasses import replace
from pathlib import Path

from coding_harness.eval.loader import load_task
from coding_harness.eval.models import Budget
from coding_harness.runtime import loop as loop_module
from coding_harness.runtime.guard import NoProgressGuard
from coding_harness.runtime.model import ModelConfig, ModelResult
from coding_harness.runtime.state import CheckpointStore, SessionState
from coding_harness.runtime.tools import ToolResult

ROOT = Path(__file__).resolve().parents[1]
TASK = load_task(ROOT / "tasks" / "py-bugfix-0007")


class FakeSandbox:
    def start_session(self, *, image: str, workspace: Path) -> str:
        return "container-1"

    def stop_session(self, container_id: str) -> None:
        return None


class FakeTools:
    def __init__(self, workspace: Path, sandbox: FakeSandbox, container_id: str) -> None:
        self.workspace = workspace

    def execute(self, name: str, args: dict) -> ToolResult:
        raise AssertionError("tools must not execute in budget tests")


class FakeClient:
    def __init__(self, responses: list[ModelResult]) -> None:
        self.responses = responses

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResult:
        return self.responses.pop(0)


def _model_result() -> ModelResult:
    return ModelResult(
        content='{"final": "done"}',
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
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "a.txt").write_text("hello\n", encoding="utf-8")
    return workspace, tmp_path / "trace"


def _run(task, workspace: Path, trace_dir: Path):
    return loop_module.run_baseline(
        task,
        workspace,
        trace_dir,
        ModelConfig(base_url="http://example.invalid", model="test-model"),
        FakeSandbox(),
        max_steps=5,
        context_window=8_192,
    )


def test_wall_budget_stops_before_model_call(tmp_path: Path, monkeypatch) -> None:
    workspace, trace_dir = _prepare(tmp_path, monkeypatch, [])
    task = replace(
        TASK,
        budget=Budget(wall_seconds=0, max_steps=5, max_tokens=1_000, max_cost_usd=1.0),
    )

    result = _run(task, workspace, trace_dir)

    assert result.end_reason == "budget_exhausted"
    assert result.answer == "wall clock budget exhausted"


def test_token_budget_stops_after_response(tmp_path: Path, monkeypatch) -> None:
    workspace, trace_dir = _prepare(tmp_path, monkeypatch, [_model_result()])
    task = replace(
        TASK,
        budget=Budget(wall_seconds=60, max_steps=5, max_tokens=1, max_cost_usd=1.0),
    )

    result = _run(task, workspace, trace_dir)

    assert result.end_reason == "budget_exhausted"
    assert result.answer == "token budget exhausted"


def test_resume_uses_accumulated_wall_budget(tmp_path: Path, monkeypatch) -> None:
    workspace, trace_dir = _prepare(tmp_path, monkeypatch, [])
    state = SessionState(
        session_id="s_resume",
        task_id=TASK.id,
        run_id="run-resume",
        step=0,
        history=[],
        tool_results=[],
        parent_envelope=None,
        tokens_in=0,
        tokens_out=0,
        cost_usd=0.0,
        guard_state=NoProgressGuard().to_dict(),
        status="failed",
        wall_ms=10_000,
    )
    store = CheckpointStore(trace_dir / "session.db")
    store.save_checkpoint(state)
    store.close()
    task = replace(
        TASK,
        budget=Budget(
            wall_seconds=1, max_steps=5, max_tokens=1_000, max_cost_usd=1.0
        ),
    )

    result = loop_module.run_baseline(
        task,
        workspace,
        trace_dir,
        ModelConfig(base_url="http://example.invalid", model="test-model"),
        FakeSandbox(),
        max_steps=5,
        context_window=8_192,
        resume=True,
    )

    assert result.end_reason == "budget_exhausted"
    assert result.answer == "wall clock budget exhausted"


def test_cost_budget_uses_pricing(tmp_path: Path, monkeypatch) -> None:
    workspace, trace_dir = _prepare(tmp_path, monkeypatch, [_model_result()])
    monkeypatch.setattr(
        loop_module, "estimate_cost", lambda **kwargs: (1.0, "test-v1")
    )
    task = replace(
        TASK,
        budget=Budget(wall_seconds=60, max_steps=5, max_tokens=1_000, max_cost_usd=0.5),
    )

    result = _run(task, workspace, trace_dir)

    assert result.end_reason == "budget_exhausted"
    assert result.answer == "cost budget exhausted"
    assert result.pricing_version == "test-v1"