from coding_harness.runtime.actions import parse_action, unwrap_args


def test_unwrap_nested_args() -> None:
    assert unwrap_args({"args": {"path": "src/parser.py"}}) == {"path": "src/parser.py"}
    assert unwrap_args({"path": "src/parser.py"}) == {"path": "src/parser.py"}
    assert unwrap_args(None) == {}


def test_plain_json_action() -> None:
    assert parse_action('{"tool": "read_file", "args": {"path": "src/parser.py"}}') == {
        "tool": "read_file",
        "args": {"path": "src/parser.py"},
    }


def test_fenced_json_action() -> None:
    text = '```json\n{"final": "done"}\n```'
    assert parse_action(text) == {"final": "done"}


def test_reasoning_before_json() -> None:
    text = 'I should inspect the file first.\n{"tool": "list_files", "args": {"path": "."}}'
    assert parse_action(text) == {"tool": "list_files", "args": {"path": "."}}


def test_invalid_action_returns_none() -> None:
    assert parse_action("I cannot decide.") is None
    assert parse_action('{"something": 1}') is None