import json
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from coding_harness.eval.loader import load_task
from coding_harness.runtime import loop as loop_module
from coding_harness.runtime.model import ModelConfig, ModelResult
from coding_harness.runtime.tools import ToolResult
from coding_harness.service import (
    HarnessService,
    SessionSpec,
    SessionStatus,
    WorkspaceLeasedError,
)

ROOT = Path(__file__).resolve().parents[1]
TASK = load_task(ROOT / "tasks" / "py-bugfix-0007")


class FakeSandbox:
    def start_session(self, *, image: str, workspace: Path) -> str:
        return "container-1"

    def stop_session(self, container_id: str) -> None:
        return None


class FakeTools:
    calls: list[tuple[str, dict]] = []

    def __init__(self, workspace: Path, sandbox: FakeSandbox, container_id: str) -> None:
        self.workspace = workspace

    def execute(self, name: str, args: dict) -> ToolResult:
        FakeTools.calls.append((name, args))
        return ToolResult(name, True, "ok", 0, 1, "read")


class SequenceClient:
    def __init__(self, responses: list[ModelResult]) -> None:
        self.responses = responses

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResult:
        return self.responses.pop(0)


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


def _spec(
    tmp_path: Path,
    monkeypatch,
    responses: list[ModelResult],
    *,
    name: str = "repo",
    **overrides,
) -> SessionSpec:
    monkeypatch.setattr(loop_module, "DockerSandbox", FakeSandbox)
    monkeypatch.setattr(loop_module, "BaselineTools", FakeTools)
    monkeypatch.setattr(loop_module, "_git_info", lambda workspace: ("main", "abc123"))
    monkeypatch.setattr(loop_module, "fs_snapshot_sha", lambda workspace: "0" * 64)
    monkeypatch.setattr(
        loop_module, "ChatClient", lambda config: SequenceClient(responses)
    )
    FakeTools.calls = []
    workspace = tmp_path / name
    workspace.mkdir()
    (workspace / "a.txt").write_text("hello\n", encoding="utf-8")
    spec = SessionSpec(
        task=TASK,
        workspace=workspace,
        trace_dir=tmp_path / f"trace_{name}",
        model_config=ModelConfig(
            base_url="http://example.invalid",
            model="test-model",
        ),
        sandbox=FakeSandbox(),
        max_steps=5,
        context_window=8_192,
    )
    return replace(spec, **overrides)


def _wait_for(predicate, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("condition was not met before timeout")


def test_run_sync_reports_status_events_and_stats(
    tmp_path: Path, monkeypatch
) -> None:
    spec = _spec(tmp_path, monkeypatch, [_model_result('{"final": "done"}')])
    service = HarnessService()

    result = service.run_sync(spec)

    assert result.answer == "done"
    assert result.session_id.startswith("s_")
    info = service.get(result.session_id)
    assert info.status is SessionStatus.COMPLETED
    assert info.end_reason == "completed"
    events = service.events(result.session_id)
    assert events[0]["type"] == "session.started"
    assert events[-1]["type"] == "session.ended"
    tail = service.events(result.session_id, after_seq=2)
    assert tail[0]["seq"] == 3
    stats = service.stats(result.session_id)
    assert stats["status"] == "completed"
    assert stats["steps"] == 1
    assert stats["tokens_in"] == 10


def test_cancel_during_model_call_marks_session_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingClient:
        def chat(
            self, messages: list[dict], tools: list[dict] | None = None
        ) -> ModelResult:
            started.set()
            release.wait(5)
            return _model_result('{"final": "late"}')

    spec = _spec(tmp_path, monkeypatch, [])
    monkeypatch.setattr(loop_module, "ChatClient", lambda config: BlockingClient())
    service = HarnessService()
    info = service.create_session(spec)
    handle = service.start(info.session_id)

    assert started.wait(5)
    assert service.cancel(info.session_id) is True
    release.set()
    final = handle.wait(5)

    assert final.status is SessionStatus.CANCELLED
    assert final.end_reason == "cancelled"
    ended = [
        event
        for event in service.events(info.session_id)
        if event["type"] == "session.ended"
    ]
    assert ended[-1]["data"]["reason"] == "user_cancelled"


def test_approval_roundtrip_allows_tool_execution(
    tmp_path: Path, monkeypatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            _model_result(
                '{"tool": "run_shell", "args": {"command": "mv a b"}}'
            ),
            _model_result('{"final": "done"}'),
        ],
        approval_mode="ask",
    )
    service = HarnessService()
    info = service.create_session(spec)
    handle = service.start(info.session_id)

    pending = _wait_for(lambda: service.pending_approvals(info.session_id))
    _wait_for(
        lambda: service.get(info.session_id).status
        is SessionStatus.WAITING_APPROVAL
    )
    assert pending[0]["tool"] == "run_shell"
    assert service.resolve_approval(
        info.session_id, pending[0]["call_id"], True
    )

    final = handle.wait(5)

    assert final.status is SessionStatus.COMPLETED
    assert FakeTools.calls == [("run_shell", {"command": "mv a b"})]
    resolved = [
        event
        for event in service.events(info.session_id)
        if event["type"] == "approval.resolved"
    ]
    assert resolved[-1]["data"]["decision"] == "approved"


def test_approval_timeout_denies_without_executing_tool(
    tmp_path: Path, monkeypatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            _model_result(
                '{"tool": "run_shell", "args": {"command": "mv a b"}}'
            ),
            _model_result('{"final": "done"}'),
        ],
        approval_mode="ask",
        approval_timeout_s=0.05,
    )
    service = HarnessService()

    result = service.run_sync(spec)

    assert result.answer == "done"
    assert FakeTools.calls == []
    resolved = [
        event
        for event in service.events(result.session_id)
        if event["type"] == "approval.resolved"
    ]
    assert resolved[-1]["data"]["decision"] == "denied"


def test_cancel_during_tool_execution_marks_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingTools(FakeTools):
        def execute(self, name: str, args: dict) -> ToolResult:
            started.set()
            release.wait(5)
            return super().execute(name, args)

    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            _model_result('{"tool": "read_file", "args": {"path": "a.txt"}}'),
            _model_result('{"final": "late"}'),
        ],
        max_steps=1,
    )
    monkeypatch.setattr(loop_module, "BaselineTools", BlockingTools)
    service = HarnessService()
    info = service.create_session(spec)
    handle = service.start(info.session_id)

    assert started.wait(5)
    assert service.cancel(info.session_id) is True
    release.set()
    final = handle.wait(5)

    assert final.status is SessionStatus.CANCELLED
    assert final.end_reason == "cancelled"


def test_cancel_while_waiting_approval_marks_cancelled(
    tmp_path: Path, monkeypatch
) -> None:
    spec = _spec(
        tmp_path,
        monkeypatch,
        [
            _model_result(
                '{"tool": "run_shell", "args": {"command": "mv a b"}}'
            ),
            _model_result('{"final": "late"}'),
        ],
        approval_mode="ask",
        max_steps=1,
    )
    service = HarnessService()
    info = service.create_session(spec)
    handle = service.start(info.session_id)

    _wait_for(lambda: service.pending_approvals(info.session_id))
    assert service.cancel(info.session_id) is True
    final = handle.wait(5)

    assert final.status is SessionStatus.CANCELLED
    assert final.end_reason == "cancelled"
    assert FakeTools.calls == []


def test_resume_keeps_session_id(tmp_path: Path, monkeypatch) -> None:
    responses = [
        _model_result('{"tool": "read_file", "args": {"path": "a.txt"}}'),
        _model_result('{"final": "done"}'),
    ]
    spec = _spec(tmp_path, monkeypatch, responses, max_steps=1)
    first = HarnessService().run_sync(spec)
    assert first.end_reason == "max_steps"
    assert len(FakeTools.calls) == 1

    resumed_spec = replace(spec, resume=True, max_steps=3)
    second = HarnessService().run_sync(resumed_spec)

    assert second.session_id == first.session_id
    assert second.end_reason == "completed"
    assert second.answer == "done"
    assert len(FakeTools.calls) == 1


def test_dot_session_id_is_rejected(tmp_path: Path, monkeypatch) -> None:
    spec = _spec(tmp_path, monkeypatch, [])
    service = HarnessService()

    with pytest.raises(ValueError):
        service.create_session(replace(spec, session_id="."))
    service.close()


def test_log_events_emits_structured_trace_lines(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    spec = _spec(
        tmp_path, monkeypatch, [_model_result('{"final": "done"}')]
    )
    service = HarnessService(log_events=True)

    service.run_sync(spec)

    error = capsys.readouterr().err
    assert '"event": "session.started"' in error
    assert '"event": "model.response"' in error
    assert '"event": "session.ended"' in error
    assert "content_text" not in error
    service.close()


def test_state_root_writes_layout_meta_and_stats(
    tmp_path: Path, monkeypatch
) -> None:
    spec = _spec(tmp_path, monkeypatch, [_model_result('{"final": "done"}')])
    state_root = tmp_path / "state"
    service = HarnessService(state_root=state_root)

    result = service.run_sync(spec)

    session_dir = state_root / "sessions" / result.session_id
    assert (session_dir / "meta.json").is_file()
    assert (session_dir / "traces" / "events.jsonl").is_file()
    stats = json.loads(
        (session_dir / "stats.json").read_text(encoding="utf-8")
    )
    assert stats["status"] == "completed"
    assert stats["steps"] == 1
    entry = service.registry.get(result.session_id)
    assert entry is not None
    assert entry.status == "completed"
    assert entry.meta["task_id"] == TASK.id
    service.close()


def test_workspace_lease_rejects_second_active_session(
    tmp_path: Path, monkeypatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingClient:
        def chat(
            self, messages: list[dict], tools: list[dict] | None = None
        ) -> ModelResult:
            started.set()
            release.wait(5)
            return _model_result('{"final": "done"}')

    spec = _spec(tmp_path, monkeypatch, [])
    monkeypatch.setattr(loop_module, "ChatClient", lambda config: BlockingClient())
    service = HarnessService(state_root=tmp_path / "state")
    info = service.create_session(spec)
    handle = service.start(info.session_id)
    assert started.wait(5)

    with pytest.raises(WorkspaceLeasedError):
        service.create_session(
            replace(
                spec,
                trace_dir=tmp_path / "trace_duplicate",
                session_id=None,
            )
        )

    assert service.cancel(info.session_id) is True
    release.set()
    final = handle.wait(5)
    assert final.status is SessionStatus.CANCELLED
    service.close()


def test_shutdown_interrupts_running_session(
    tmp_path: Path, monkeypatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingClient:
        def chat(
            self, messages: list[dict], tools: list[dict] | None = None
        ) -> ModelResult:
            started.set()
            release.wait(5)
            return _model_result('{"final": "late"}')

    spec = _spec(tmp_path, monkeypatch, [])
    monkeypatch.setattr(loop_module, "ChatClient", lambda config: BlockingClient())
    service = HarnessService(state_root=tmp_path / "state")
    info = service.create_session(spec)
    handle = service.start(info.session_id)
    assert started.wait(5)

    service.shutdown(timeout=0.05)

    assert service.get(info.session_id).status is SessionStatus.INTERRUPTED
    release.set()
    final = handle.wait(5)
    assert final.status is SessionStatus.INTERRUPTED
    service.close()


def test_recover_and_resume_after_restart(tmp_path: Path, monkeypatch) -> None:
    started = threading.Event()
    release = threading.Event()
    blocked_once = threading.Event()
    responses = [
        _model_result('{"final": "first"}'),
        _model_result('{"final": "resumed"}'),
    ]

    class BlockingOnceClient:
        def chat(
            self, messages: list[dict], tools: list[dict] | None = None
        ) -> ModelResult:
            if not blocked_once.is_set():
                blocked_once.set()
                started.set()
                release.wait(5)
            return responses.pop(0)

    spec = _spec(tmp_path, monkeypatch, responses, max_steps=3)
    monkeypatch.setattr(
        loop_module, "ChatClient", lambda config: BlockingOnceClient()
    )
    state_root = tmp_path / "state"
    first = HarnessService(state_root=state_root)
    info = first.create_session(spec)
    handle = first.start(info.session_id)
    assert started.wait(5)
    assert first.interrupt(info.session_id) is True
    release.set()
    interrupted = handle.wait(5)
    assert interrupted.status is SessionStatus.INTERRUPTED
    first.close()

    def loader(entry, meta):
        return replace(
            spec,
            workspace=Path(meta["workspace"]),
            trace_dir=Path(entry.trace_dir),
            resume=True,
            session_id=entry.session_id,
        )

    second = HarnessService(state_root=state_root, spec_loader=loader)
    assert second.recover() == []
    resumed = second.resume(info.session_id).wait(5)

    assert resumed.status is SessionStatus.COMPLETED
    assert resumed.session_id == info.session_id
    second.close()