import json
from pathlib import Path

from jsonschema import Draft202012Validator

from coding_harness.runtime.trace import TraceRecorder

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads(
    (ROOT / "docs" / "schemas" / "trace.schema.json").read_text(encoding="utf-8")
)


def _event(recorder: TraceRecorder) -> None:
    recorder.add(
        "state.transition",
        {"from": "idle", "to": "thinking"},
        span_id="sp_session",
        parent_span_id=None,
        turn=1,
        step=0,
        actor_kind="harness",
        actor_id="runtime",
    )


def _events(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_append_continues_seq_and_drops_torn_tail(tmp_path: Path) -> None:
    trace_dir = tmp_path / "trace"
    recorder = TraceRecorder(trace_dir, "s_test")
    _event(recorder)
    recorder.close()
    path = trace_dir / "events.jsonl"
    assert [event["seq"] for event in _events(path)] == [1]

    with path.open("ab") as handle:
        handle.write(b'{"seq": 99, "type": "torn')

    resumed = TraceRecorder(trace_dir, "s_test", append=True)
    _event(resumed)
    resumed.checkpoint_saved("cp_0001_test", "{}", at_seq=resumed.seq, step=1)
    resumed.checkpoint_loaded("cp_0001_test", at_seq=2)
    resumed.session_resumed("cp_0001_test", from_seq=2)
    resumed.close()

    events = _events(path)
    assert [event["seq"] for event in events] == [1, 2, 3, 4, 5]
    validator = Draft202012Validator(SCHEMA)
    for event in events:
        errors = list(validator.iter_errors(event))
        assert not errors, (event["seq"], errors[0].message if errors else "")