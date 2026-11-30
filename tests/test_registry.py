from pathlib import Path

from coding_harness.service.registry import (
    RegistryEntry,
    SessionRegistry,
    WorkspaceLeasedError,
    normalize_workspace,
)


def _entry(
    session_id: str,
    workspace: Path,
    *,
    status: str = "created",
    meta: dict | None = None,
) -> RegistryEntry:
    return RegistryEntry(
        session_id=session_id,
        task_id="py-bugfix-0007",
        status=status,
        workspace_path=normalize_workspace(workspace),
        trace_dir=str(workspace / "traces"),
        model="test-model",
        created_at="2026-11-30T00:00:00Z",
        updated_at="2026-11-30T00:00:00Z",
        meta=meta or {"task_id": "py-bugfix-0007"},
    )


def test_duplicate_active_workspace_is_rejected(tmp_path: Path) -> None:
    registry = SessionRegistry(tmp_path / "registry.db")
    workspace = tmp_path / "repo"
    registry.create(_entry("s1", workspace))

    try:
        registry.create(_entry("s2", workspace))
    except WorkspaceLeasedError as exc:
        assert exc.workspace == normalize_workspace(workspace)
    else:
        raise AssertionError("second session should have been rejected")
    finally:
        registry.close()


def test_terminal_status_releases_workspace(tmp_path: Path) -> None:
    registry = SessionRegistry(tmp_path / "registry.db")
    workspace = tmp_path / "repo"
    registry.create(_entry("s1", workspace))
    registry.update("s1", status="cancelled", end_reason="cancelled")

    registry.create(_entry("s2", workspace))

    assert registry.get("s2") is not None
    registry.close()


def test_registry_persists_across_instances(tmp_path: Path) -> None:
    path = tmp_path / "registry.db"
    first = SessionRegistry(path)
    first.create(_entry("s1", tmp_path / "repo", meta={"k": "v"}))
    first.close()

    second = SessionRegistry(path)
    entry = second.get("s1")

    assert entry is not None
    assert entry.task_id == "py-bugfix-0007"
    assert entry.meta == {"k": "v"}
    second.close()


def test_recover_running_marks_sessions_interrupted(tmp_path: Path) -> None:
    registry = SessionRegistry(tmp_path / "registry.db")
    registry.create(_entry("running", tmp_path / "a", status="running"))
    registry.create(_entry("waiting", tmp_path / "b", status="waiting_approval"))
    registry.create(_entry("done", tmp_path / "c", status="completed"))

    recovered = registry.recover_running()

    assert {entry.session_id for entry in recovered} == {"running", "waiting"}
    assert registry.get("running").status == "interrupted"
    assert registry.get("running").end_reason == "interrupted"
    assert registry.get("waiting").status == "interrupted"
    assert registry.get("done").status == "completed"
    registry.close()