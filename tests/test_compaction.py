import json
from pathlib import Path

from jsonschema import Draft202012Validator

from coding_harness.runtime.compaction import (
    summarize_history,
    summarize_tool_results,
)
from coding_harness.runtime.envelope import build_envelope

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads(
    (ROOT / "docs" / "schemas" / "envelope.schema.json").read_text(encoding="utf-8")
)


def test_history_summary_is_none_below_keep_limit() -> None:
    history = [{"role": "assistant", "content": "step"}] * 3

    assert summarize_history(history, "fix it", keep_last=5) is None


def test_history_summary_contains_goal_and_count() -> None:
    history = [{"role": "assistant", "content": f"step {i}"} for i in range(8)]

    summary = summarize_history(history, "fix it", keep_last=5)

    assert summary is not None
    assert "goal: fix it" in summary
    assert "older_messages: 3" in summary


def test_tool_summary_keeps_only_older_entries() -> None:
    results = [
        {"call_id": str(i), "tool": "read_file", "content": "x" * 100, "ok": True}
        for i in range(6)
    ]

    summary = summarize_tool_results(results, keep_last=4)

    assert summary is not None
    assert "older_results: 2" in summary


def test_envelope_marks_compaction_and_stays_valid() -> None:
    history = [{"role": "assistant", "content": f"step {i}"} for i in range(8)]
    tool_results = [
        {"call_id": str(i), "tool": "read_file", "content": "x" * 100, "ok": True}
        for i in range(6)
    ]

    envelope, _ = build_envelope(
        session_id="s_test",
        turn=1,
        step=8,
        issue="Fix it.",
        repo_map="src/a.py",
        history=history,
        tool_results=tool_results,
        directive="Step 8.",
        window=16_384,
        compaction=True,
    )

    assert envelope["builder"]["features"]["compaction"] is True
    assert "compaction:history" in envelope["warnings"]
    assert "compaction:tool_results" in envelope["warnings"]
    errors = list(Draft202012Validator(SCHEMA).iter_errors(envelope))
    assert not errors, errors[0].message if errors else ""