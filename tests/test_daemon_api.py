import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

from coding_harness.daemon import DaemonConfig, create_app
from coding_harness.daemon.__main__ import main
from coding_harness.daemon.tasks import make_spec_loader
from coding_harness.eval.loader import load_task
from coding_harness.runtime import loop as loop_module
from coding_harness.runtime.model import ModelConfig, ModelResult
from coding_harness.runtime.tools import ToolResult
from coding_harness.service import HarnessService
from coding_harness.service.task_meta import snapshot_task, task_from_snapshot

ROOT = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": "Bearer test-token"}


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


def _build(
    tmp_path: Path,
    monkeypatch,
    responses: list[ModelResult],
    *,
    max_sessions: int = 4,
) -> tuple[DaemonConfig, HarnessService, object]:
    monkeypatch.setattr(loop_module, "DockerSandbox", FakeSandbox)
    monkeypatch.setattr(loop_module, "BaselineTools", FakeTools)
    monkeypatch.setattr(loop_module, "_git_info", lambda workspace: ("main", "abc123"))
    monkeypatch.setattr(loop_module, "fs_snapshot_sha", lambda workspace: "0" * 64)
    monkeypatch.setattr(
        loop_module, "ChatClient", lambda config: SequenceClient(responses)
    )
    FakeTools.calls = []
    config = DaemonConfig(
        state_dir=tmp_path / "state",
        tasks_dir=ROOT / "tasks",
        token="test-token",
        model_config=ModelConfig(
            base_url="http://example.invalid",
            model="test-model",
        ),
        workspace_root=tmp_path / "repos",
        harness_commit="test-commit",
        max_sessions=max_sessions,
        sandbox_factory=FakeSandbox,
    )
    service = HarnessService(
        config.state_dir,
        spec_loader=make_spec_loader(config),
    )
    return config, service, create_app(service, config)


def _wait_status(client: TestClient, session_id: str, wanted: set[str]) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = client.get(f"/v1/sessions/{session_id}", headers=AUTH)
        payload = response.json()
        if payload["status"] in wanted:
            return payload
        time.sleep(0.02)
    raise AssertionError(f"session {session_id} did not reach {wanted}")


def test_health_is_open_and_v1_requires_token(
    tmp_path: Path, monkeypatch
) -> None:
    _, _, app = _build(tmp_path, monkeypatch, [])

    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        response = client.get("/v1/sessions")
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "unauthorized"
        response = client.get(
            "/v1/sessions", headers={"Authorization": "Bearer wrong"}
        )
        assert response.status_code == 401
        metrics = client.get("/metrics", headers=AUTH)
        assert metrics.status_code == 200
        assert "harness_sessions_total" in metrics.text


def test_create_start_and_complete(tmp_path: Path, monkeypatch) -> None:
    _, _, app = _build(
        tmp_path, monkeypatch, [_model_result('{"final": "done"}')]
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={"task_id": "py-bugfix-0007", "max_steps": 1},
            headers=AUTH,
        )
        assert response.status_code == 201, response.text
        session_id = response.json()["session_id"]

        response = client.post(
            f"/v1/sessions/{session_id}/start", headers=AUTH
        )
        assert response.status_code == 202
        info = _wait_status(client, session_id, {"completed"})
        assert info["end_reason"] == "completed"

        stats = client.get(
            f"/v1/sessions/{session_id}/stats", headers=AUTH
        ).json()
        assert stats["steps"] == 1
        assert stats["status"] == "completed"

        events = client.get(
            f"/v1/sessions/{session_id}/events", headers=AUTH
        )
        assert events.status_code == 200
        assert "event: session.started" in events.text
        assert "event: session.ended" in events.text


def test_sse_last_event_id_skips_earlier_events(
    tmp_path: Path, monkeypatch
) -> None:
    _, _, app = _build(
        tmp_path, monkeypatch, [_model_result('{"final": "done"}')]
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={"task_id": "py-bugfix-0007", "max_steps": 1},
            headers=AUTH,
        )
        session_id = response.json()["session_id"]
        client.post(f"/v1/sessions/{session_id}/start", headers=AUTH)
        _wait_status(client, session_id, {"completed"})

        response = client.get(
            f"/v1/sessions/{session_id}/events",
            headers={**AUTH, "Last-Event-ID": "5"},
        )
        ids = [
            int(line.split(":", 1)[1])
            for line in response.text.splitlines()
            if line.startswith("id: ")
        ]
        assert ids and min(ids) > 5


def test_approval_roundtrip(tmp_path: Path, monkeypatch) -> None:
    _, _, app = _build(
        tmp_path,
        monkeypatch,
        [
            _model_result(
                '{"tool": "run_shell", "args": {"command": "mv a b"}}'
            ),
            _model_result('{"final": "done"}'),
        ],
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={
                "task_id": "py-bugfix-0007",
                "approval_mode": "ask",
                "max_steps": 2,
            },
            headers=AUTH,
        )
        session_id = response.json()["session_id"]
        client.post(f"/v1/sessions/{session_id}/start", headers=AUTH)

        deadline = time.monotonic() + 10
        pending: list[dict] = []
        while time.monotonic() < deadline:
            pending = client.get(
                f"/v1/sessions/{session_id}/approvals", headers=AUTH
            ).json()["pending"]
            if pending:
                break
            time.sleep(0.02)
        assert pending
        call_id = pending[0]["call_id"]

        response = client.post(
            f"/v1/sessions/{session_id}/approvals/{call_id}",
            json={"decision": "allow"},
            headers=AUTH,
        )
        assert response.status_code == 200
        _wait_status(client, session_id, {"completed"})
        assert FakeTools.calls == [("run_shell", {"command": "mv a b"})]


def test_create_validation_and_session_limit(
    tmp_path: Path, monkeypatch
) -> None:
    _, _, app = _build(tmp_path, monkeypatch, [], max_sessions=1)

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={"task_id": "a", "repo": "b"},
            headers=AUTH,
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"

        response = client.post(
            "/v1/sessions",
            json={"task_id": "py-bugfix-0007"},
            headers=AUTH,
        )
        assert response.status_code == 201
        response = client.post(
            "/v1/sessions",
            json={"task_id": "py-bugfix-0007"},
            headers=AUTH,
        )
        assert response.status_code == 429
        assert response.json()["error"]["code"] == "limit_exceeded"


def test_repo_session_rejects_traversal(tmp_path: Path, monkeypatch) -> None:
    repos = tmp_path / "repos"
    repos.mkdir()
    _, _, app = _build(tmp_path, monkeypatch, [])

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={"repo": "../escape"},
            headers=AUTH,
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"


def test_stats_and_metrics_include_trace_aggregates(
    tmp_path: Path, monkeypatch
) -> None:
    _, _, app = _build(
        tmp_path,
        monkeypatch,
        [
            _model_result(
                '{"tool": "read_file", "args": {"path": "a.txt"}}'
            ),
            _model_result('{"final": "done"}'),
        ],
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={"task_id": "py-bugfix-0007", "max_steps": 2},
            headers=AUTH,
        )
        session_id = response.json()["session_id"]
        client.post(f"/v1/sessions/{session_id}/start", headers=AUTH)
        _wait_status(client, session_id, {"completed"})

        stats = client.get(
            f"/v1/sessions/{session_id}/stats", headers=AUTH
        ).json()
        metrics = stats["metrics"]
        assert metrics["steps"] == 2
        assert metrics["tool_calls"] == 1
        assert metrics["tool_calls_by_name"]["read_file"] == 1
        assert metrics["tool_calls_by_tool_risk"]["read_file"]["read"] == 1
        assert metrics["model_responses"] == 2
        assert metrics["tokens_in"] == 20

        persisted = json.loads(
            (
                tmp_path
                / "state"
                / "sessions"
                / session_id
                / "stats.json"
            ).read_text(encoding="utf-8")
        )
        assert persisted["metrics"]["tool_calls"] == 1

        text = client.get("/metrics", headers=AUTH).text
        assert (
            'harness_tool_calls_total{risk="read",tool="read_file"} 1'
            in text
        )
        assert 'harness_model_calls_total{result="ok"} 2' in text
        assert 'harness_tokens_total{direction="in"} 20' in text
        assert 'harness_sessions_total{status="completed"} 1' in text


def test_dot_names_are_rejected(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "repos").mkdir()
    _, _, app = _build(tmp_path, monkeypatch, [])

    with TestClient(app) as client:
        for name in (".", ".."):
            for key in ("task_id", "repo"):
                response = client.post(
                    "/v1/sessions", json={key: name}, headers=AUTH
                )
                assert response.status_code == 400, (key, name, response.text)
                assert (
                    response.json()["error"]["code"] == "invalid_request"
                )


def test_repo_session_copies_managed_workspace(
    tmp_path: Path, monkeypatch
) -> None:
    repo = tmp_path / "repos" / "demo"
    repo.mkdir(parents=True)
    (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
    _, service, app = _build(
        tmp_path, monkeypatch, [_model_result('{"final": "done"}')]
    )

    with TestClient(app) as client:
        response = client.post(
            "/v1/sessions",
            json={"repo": "demo", "goal": "inspect", "max_steps": 1},
            headers=AUTH,
        )
        assert response.status_code == 201, response.text
        session_id = response.json()["session_id"]
        client.post(f"/v1/sessions/{session_id}/start", headers=AUTH)
        _wait_status(client, session_id, {"completed"})

        entry = service.registry.get(session_id)
        assert entry is not None
        assert entry.meta["task_snapshot"]["category"] == "repo-session"
        assert (Path(entry.meta["workspace"]) / "a.py").is_file()


def test_task_snapshot_round_trip() -> None:
    task = load_task(ROOT / "tasks" / "py-bugfix-0007")

    restored = task_from_snapshot(snapshot_task(task))

    assert restored.id == task.id
    assert restored.budget == task.budget
    assert restored.setup == task.setup
    assert restored.grading.allowed_paths == task.grading.allowed_paths
    assert restored.grading.mode == task.grading.mode


def test_main_refuses_remote_without_flag(monkeypatch) -> None:
    monkeypatch.setenv("HARNESS_API_TOKEN", "test-token")

    assert main(["--host", "0.0.0.0", "--port", "0"]) == 2


def test_main_requires_token(monkeypatch) -> None:
    monkeypatch.delenv("HARNESS_API_TOKEN", raising=False)

    assert main(["--host", "127.0.0.1", "--port", "0"]) == 2


def test_config_repr_hides_secrets(tmp_path: Path) -> None:
    config = DaemonConfig(
        state_dir=tmp_path,
        tasks_dir=tmp_path,
        token="secret-token",
        model_config=ModelConfig(
            base_url="http://example.invalid",
            model="test-model",
            api_key="sk-secret",
        ),
    )

    assert "secret-token" not in repr(config)
    assert "sk-secret" not in repr(config.model_config)