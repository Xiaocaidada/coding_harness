from pathlib import Path

from coding_harness.runtime.state import CheckpointStore, SessionState


def _state(step: int) -> SessionState:
    return SessionState(
        session_id="s_test",
        task_id="task-1",
        run_id="run-1",
        step=step,
        history=[{"role": "assistant", "content": f"step {step}"}],
        tool_results=[
            {
                "call_id": f"call_{step}",
                "tool": "read_file",
                "content": "x",
                "ok": True,
            }
        ],
        parent_envelope={"envelope_id": "e" * 64},
        tokens_in=10 * step,
        tokens_out=2 * step,
        cost_usd=0.01 * step,
        guard_state={"max_identical": 2, "counts": {}, "patch_applied": False},
        applied_patches=("a" * 64,),
        repo_map="src/a.py (1 bytes)",
        container_id="container-1",
        status="running",
        last_seq=step * 3,
        wall_ms=step * 100,
    )


def test_state_round_trip() -> None:
    original = _state(2)

    restored = SessionState.from_json(original.to_json())

    assert restored == original


def test_checkpoint_store_loads_latest(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "session.db")
    first = store.save_checkpoint(_state(1))
    second = store.save_checkpoint(_state(2))

    loaded = store.load_latest()

    assert loaded is not None
    assert loaded.checkpoint_id == second
    assert loaded.state.step == 2
    assert first != second
    store.close()


def test_tool_results_are_queryable_by_call_and_signature(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "session.db")
    result = {
        "name": "read_file",
        "ok": True,
        "output": "data",
        "exit_code": 0,
        "duration_ms": 1,
        "risk_tier": "read",
    }
    store.record_tool_call(
        session_id="s_test",
        call_id="call_1",
        step=1,
        name="read_file",
        signature="read_file:{}",
        status="completed",
        result=result,
    )

    assert store.get_tool_result(session_id="s_test", call_id="call_1", step=1) == result
    assert (
        store.get_tool_result(session_id="s_test", signature="read_file:{}", step=1)
        == result
    )
    assert store.get_tool_result(session_id="s_test", call_id="call_1", step=2) is None
    store.close()


def test_applied_patches_survive_store_round_trip(tmp_path: Path) -> None:
    store = CheckpointStore(tmp_path / "session.db")
    patch_sha = "b" * 64

    store.record_patch(session_id="s_test", patch_sha=patch_sha)

    assert store.applied_patches("s_test") == {patch_sha}
    store.close()