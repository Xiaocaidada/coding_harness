import json
from pathlib import Path

from coding_harness.eval.sandbox import DockerSandbox
from coding_harness.runtime.policy import Decision, PolicyEngine
from coding_harness.runtime.redaction import redact_text, redact_value
from coding_harness.runtime.tools import BaselineTools
from coding_harness.runtime.trace import TraceRecorder


class FakeSandbox:
    pass


def test_redacts_common_secret_shapes() -> None:
    text = (
        "sk-abcdefghijklmnopqrstuvwxyz\n"
        "Authorization: Bearer abcdefghijklmnop\n"
        "ALIYUN_API_KEY=super-secret-value\n"
        "password: hunter2hunter2\n"
    )

    redacted = redact_text(text)

    assert "sk-abcdefghijklmnopqrstuvwxyz" not in redacted
    assert "abcdefghijklmnop" not in redacted
    assert "super-secret-value" not in redacted
    assert "hunter2hunter2" not in redacted
    assert "ALIYUN_API_KEY=" in redacted
    assert "«redacted:sha256:" in redacted


def test_redaction_preserves_normal_text() -> None:
    text = "src/parser.py: fix the quoted string parser"

    assert redact_text(text) == text


def test_redact_value_walks_nested_structures() -> None:
    value = {"a": ["sk-abcdefghijklmnop", {"b": "normal"}]}

    redacted = redact_value(value)

    assert "sk-abcdefghijklmnop" not in json.dumps(redacted, ensure_ascii=False)
    assert redacted["a"][1]["b"] == "normal"


def test_trace_redacts_events_and_blobs(tmp_path: Path) -> None:
    recorder = TraceRecorder(tmp_path / "trace", "s_test")
    secret = "ALIYUN_API_KEY=super-secret-value"
    recorder.add(
        "tool.requested",
        {
            "call_id": "c1",
            "name": "read_file",
            "args": {"path": secret},
            "args_sha": "0" * 64,
            "schema_valid": True,
        },
        span_id="sp_toolc1",
        parent_span_id="sp_turn1",
        turn=1,
        step=1,
        actor_kind="agent",
        actor_id="main",
    )
    blob_ref = recorder.blob(secret)
    recorder.close()

    events_text = (tmp_path / "trace" / "events.jsonl").read_text(encoding="utf-8")
    assert "super-secret-value" not in events_text
    assert "«redacted:sha256:" in events_text
    digest = blob_ref.split(":", 1)[1]
    blob_text = (tmp_path / "trace" / "blobs" / f"{digest}.txt").read_text(
        encoding="utf-8"
    )
    assert "super-secret-value" not in blob_text
    assert "«redacted:sha256:" in blob_text


def test_read_file_rejects_path_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    tools = BaselineTools(workspace, FakeSandbox(), "container")

    result = tools.execute("read_file", {"path": "../secret.txt"})

    assert result.ok is False
    assert "escapes workspace" in result.output


def test_destructive_shell_is_denied() -> None:
    engine = PolicyEngine(
        allowed_paths=("**",),
        forbidden_paths=(),
        mode="full_auto",
    )

    result = engine.decide("run_shell", {"command": "sh -c 'rm -rf /'"})

    assert result.decision is Decision.DENY
    assert result.risk_tier == "destructive"


def test_container_isolation_args_are_present() -> None:
    args = DockerSandbox().isolation_args()

    assert "--cap-drop" in args
    assert "ALL" in args
    assert "--security-opt" in args
    assert "no-new-privileges" in args
    assert "--pids-limit" in args
    assert "--memory" in args
    assert "--read-only" in args
    assert "--tmpfs" in args
    assert "--user" in args