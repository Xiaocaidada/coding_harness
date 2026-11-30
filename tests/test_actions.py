from coding_harness.runtime.actions import (
    parse_action,
    parse_model_output,
    unwrap_args,
)


def test_parse_action_accepts_fenced_json() -> None:
    action = parse_action('```json\n{"tool": "read_file", "args": {"path": "a"}}\n```')

    assert action == {"tool": "read_file", "args": {"path": "a"}}


def test_unwrap_accepts_nested_args() -> None:
    assert unwrap_args({"args": {"path": "a"}}) == {"path": "a"}
    assert unwrap_args({"path": "a"}) == {"path": "a"}
    assert unwrap_args("not-a-dict") == {}


def test_native_tool_calls_are_normalized() -> None:
    parsed = parse_model_output(
        "",
        True,
        [{"call_id": "c1", "name": "read_file", "args": {"args": {"path": "a"}}}],
        1,
    )

    assert parsed.calls == (("c1", "read_file", {"path": "a"}),)
    assert parsed.final_text is None


def test_native_text_final_is_accepted_without_json() -> None:
    parsed = parse_model_output("done", True, [], 1)

    assert parsed.final_text == "done"
    assert parsed.invalid is False


def test_native_empty_response_is_flagged() -> None:
    parsed = parse_model_output("  ", True, [], 1)

    assert parsed.empty is True
    assert parsed.calls == ()


def test_text_invalid_response_is_flagged() -> None:
    parsed = parse_model_output("I will read the file", False, None, 2)

    assert parsed.invalid is True
    assert parsed.final_text is None


def test_text_tool_call_uses_step_call_id() -> None:
    parsed = parse_model_output(
        '{"tool": "read_file", "args": {"path": "a"}}', False, None, 3
    )

    assert parsed.calls == (("call_3", "read_file", {"path": "a"}),)
    assert parsed.invalid is False