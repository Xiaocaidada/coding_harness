import json
from pathlib import Path

from jsonschema import Draft202012Validator

from coding_harness.runtime.envelope import ORDER, build_envelope

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads(
    (ROOT / "docs" / "schemas" / "envelope.schema.json").read_text(encoding="utf-8")
)


def test_envelope_matches_schema() -> None:
    envelope, messages = build_envelope(
        session_id="s_test",
        turn=1,
        step=1,
        issue="Fix the parser bug.",
        repo_map="src/parser.py (100 bytes)\ntests/test_parser.py (50 bytes)",
        history=[{"role": "assistant", "content": "I will inspect the parser."}],
        tool_results=[{"call_id": "call_1", "tool": "read_file", "content": "1\tcode"}],
        directive="Step 1. Respond with one JSON object.",
        window=32_768,
    )

    errors = list(Draft202012Validator(SCHEMA).iter_errors(envelope))
    assert not errors, errors[0].message if errors else ""
    assert [section["name"] for section in envelope["sections"]] == ORDER
    assert envelope["accounting"]["estimated_input"] <= envelope["budget"]["available"]
    assert messages[0]["role"] == "system"
    assert messages[1]["role"] == "user"
    assert "Fix the parser bug." in messages[1]["content"]


def test_plan_section_is_populated_and_trusted_as_agent() -> None:
    plan = '{"summary": "inspect then patch", "steps": []}'
    envelope, messages = build_envelope(
        session_id="s_test",
        turn=1,
        step=1,
        issue="Fix the parser bug.",
        repo_map="src/parser.py (100 bytes)",
        history=[],
        tool_results=[],
        directive="Step 1. Respond with one JSON object.",
        window=32_768,
        plan=plan,
    )

    errors = list(Draft202012Validator(SCHEMA).iter_errors(envelope))
    assert not errors, errors[0].message if errors else ""
    plan_section = next(
        section
        for section in envelope["sections"]
        if section["name"] == "plan"
    )
    assert plan_section["items"][0]["trust"] == "agent"
    assert plan_section["items"][0]["source"] == "plan://planner/v1"
    assert "inspect then patch" in plan_section["items"][0]["content"]
    assert "## plan" in messages[1]["content"]