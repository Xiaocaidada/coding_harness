#!/usr/bin/env python3
"""Generate the nine synthetic tasks added for the 12-task M0 set.

Usage:
    python tools/generate_tasks.py

The script only creates the nine new task directories. It never touches the
three original tasks (py-bugfix-0007, py-qa-0001, py-test-0001).
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TASKS_ROOT = REPO_ROOT / "tasks"
IMAGE = (
    "coding-harness-eval-py312:m0@sha256:"
    "55185399a5d1ac7b07a82526632d409faf22359926db38603037725056f4bb4d"
)
BASE_PARSER = TASKS_ROOT / "py-bugfix-0007" / "repo"

CONFIG_FILES = {
    "pyproject.toml": (
        '[project]\nname = "tiny-config"\nversion = "0.1.0"\n'
        'requires-python = ">=3.12"\n\n[tool.pytest.ini_options]\n'
        'testpaths = ["tests"]\n'
    ),
    "src/__init__.py": "",
    "src/config.py": '''\
import os


def app_mode() -> str:
    return os.environ["APP_MODE"]


def debug_enabled() -> bool:
    return app_mode() == "debug"


def parse_bool(value: str) -> bool:
    return value == "true"
''',
    "tests/test_config.py": '''\
from src.config import app_mode, debug_enabled, parse_bool


def test_debug_enabled_when_env_set(monkeypatch):
    monkeypatch.setenv("APP_MODE", "debug")
    assert app_mode() == "debug"
    assert debug_enabled() is True
''',
}

TEXT_FILES = {
    "pyproject.toml": (
        '[project]\nname = "tiny-text"\nversion = "0.1.0"\n'
        'requires-python = ">=3.12"\n\n[tool.pytest.ini_options]\n'
        'testpaths = ["tests"]\n'
    ),
    "src/__init__.py": "",
    "src/text.py": '''\
def truncate(value: str, limit: int) -> str:
    return value[:limit]


def slugify(value: str) -> str:
    return value.lower().replace(" ", "-")


def word_count(value: str) -> int:
    return value.count(" ") + 1
''',
    "src/formatting.py": '''\
from .text import truncate


def preview(value: str, limit: int = 20) -> str:
    return truncate(value, limit - 1)
''',
    "tests/test_text.py": '''\
from src.text import slugify, truncate, word_count


def test_truncate_basic():
    assert truncate("abc", 5) == "abc"


def test_slugify_basic():
    assert slugify("hello world") == "hello-world"


def test_word_count_basic():
    assert word_count("a b c") == 3
''',
    "tests/test_formatting.py": '''\
from src.formatting import preview


def test_preview_basic():
    assert preview("abc", 5) == "abc"
''',
}

PARSER_WHITESPACE_GOLD = (BASE_PARSER / "src" / "parser.py").read_text(
    encoding="utf-8"
).replace(
    "        self.source = source\n        self.pos = 0",
    "        source = source.strip()\n        self.source = source\n        self.pos = 0",
)

PARSER_PARSE_ALL_GOLD = (BASE_PARSER / "src" / "parser.py").read_text(
    encoding="utf-8"
).replace(
    "    def _scan_string(self, quote: str) -> Token:",
    '''\
    def parse_all(self, source: str) -> list[Node]:
        nodes = []
        index = 0
        length = len(source)
        while index < length:
            while index < length and source[index].isspace():
                index += 1
            if index >= length:
                break
            if source[index] not in ('"', "'"):
                raise ParseError("expected string literal")
            quote = source[index]
            index += 1
            value = []
            while index < length:
                ch = source[index]
                if ch == "\\\\":
                    index += 1
                    if index >= length:
                        raise ParseError("unterminated escape")
                    value.append(source[index])
                    index += 1
                    continue
                if ch == quote:
                    break
                value.append(ch)
                index += 1
            if index >= length:
                raise ParseError("unterminated string")
            nodes.append(Node("STRING", "".join(value)))
            index += 1
        return nodes

    def _scan_string(self, quote: str) -> Token:''',
)

PARSER_DEBUG_BASE = (BASE_PARSER / "src" / "parser.py").read_text(
    encoding="utf-8"
).replace(
    '''\
        token = self._scan_string(source[0])
        if self.pos != len(source):
            raise ParseError("unexpected trailing input")
        return Node("STRING", token.value)
''',
    '''\
        token = self._scan_string(source[0])
        return Node("STRING", token.value)
''',
)

PARSER_DEBUG_GOLD = PARSER_DEBUG_BASE.replace(
    "            if ch in ('\"', \"'\"):",
    "            if ch == quote:",
).replace(
    '''\
        token = self._scan_string(source[0])
        return Node("STRING", token.value)
''',
    '''\
        token = self._scan_string(source[0])
        if self.pos != len(source):
            raise ParseError("unexpected trailing input")
        return Node("STRING", token.value)
''',
)

LEXER_GOLD = r'''\
class Token:
    def __init__(self, kind, value, start):
        self.kind = kind
        self.value = value
        self.start = start


def tokenize(source: str) -> list[Token]:
    if not source or source[0] not in ('"', "'"):
        raise ValueError("expected string literal")
    quote = source[0]
    value = []
    index = 1
    while index < len(source):
        ch = source[index]
        if ch == "\\":
            index += 1
            if index >= len(source):
                raise ValueError("unterminated escape")
            value.append(source[index])
            index += 1
            continue
        if ch == quote:
            if index != len(source) - 1:
                raise ValueError("unexpected trailing input")
            return [Token("STRING", "".join(value), 0)]
        value.append(ch)
        index += 1
    raise ValueError("unterminated string")
'''

CONFIG_ENV_GOLD = CONFIG_FILES["src/config.py"].replace(
    'os.environ["APP_MODE"]', 'os.environ.get("APP_MODE", "dev")'
)

CONFIG_BOOL_GOLD = CONFIG_FILES["src/config.py"].replace(
    '''\
def parse_bool(value: str) -> bool:
    return value == "true"
''',
    '''\
def parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes", "on"}:
        return True
    if normalized in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"not a boolean: {value}")
''',
)

TEXT_CROSS_GOLD = '''\
def truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)] + "..."


def slugify(value: str) -> str:
    return value.lower().replace(" ", "-")


def word_count(value: str) -> int:
    return value.count(" ") + 1
'''

TEXT_PREVIEW_GOLD = '''\
from .text import truncate


def preview(value: str, limit: int = 20) -> str:
    return truncate(value, limit)
'''

TEXT_FEATURE_GOLD = '''\
import textwrap


def truncate(value: str, limit: int) -> str:
    return value[:limit]


def slugify(value: str) -> str:
    return value.lower().replace(" ", "-")


def word_count(value: str) -> int:
    return value.count(" ") + 1


def wrap_text(value: str, width: int) -> list[str]:
    return textwrap.wrap(value, width=width)
'''

TEXT_DEBUG_GOLD = '''\
import re


def truncate(value: str, limit: int) -> str:
    return value[:limit]


def slugify(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.strip().lower())
    return normalized.strip("-")


def word_count(value: str) -> int:
    return len(value.split())
'''


def write_files(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")


def run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"{cmd} failed: {result.stderr.strip()}")
    return result


def git_init(repo: Path) -> None:
    run(["git", "init", "-q"], repo)
    run(["git", "config", "user.email", "eval@example.com"], repo)
    run(["git", "config", "user.name", "eval"], repo)
    run(["git", "add", "-A"], repo)
    run(["git", "commit", "-qm", "base"], repo)


def make_patch(repo: Path, destination: Path, mutate) -> None:
    run(["git", "reset", "--hard", "-q", "HEAD"], repo)
    run(["git", "clean", "-fdq"], repo)
    mutate(repo)
    run(["git", "add", "-A"], repo)
    diff = run(["git", "diff", "--cached", "--binary", "HEAD"], repo).stdout
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(diff, encoding="utf-8", newline="\n")


def repo_files(template: str) -> dict[str, str]:
    if template == "parser":
        return {
            path.relative_to(BASE_PARSER).as_posix(): path.read_text(encoding="utf-8")
            for path in BASE_PARSER.rglob("*")
            if path.is_file() and ".git" not in path.parts
        }
    if template == "parser_debug":
        files = repo_files("parser")
        files["src/parser.py"] = PARSER_DEBUG_BASE
        return files
    if template == "config":
        return dict(CONFIG_FILES)
    if template == "text":
        return dict(TEXT_FILES)
    raise ValueError(f"unknown template: {template}")


def task_specs() -> list[dict]:
    return [
        {
            "id": "py-bugfix-local-0001",
            "category": "bugfix-localized",
            "template": "parser",
            "repo_url": "https://github.com/example/tiny-parser",
            "issue": "Parsing a quoted literal with leading or trailing whitespace raises ParseError. Expected: surrounding whitespace is ignored.",
            "hidden_path": "tests/test_hidden_whitespace.py",
            "hidden": '''\
from src.parser import Parser


def test_leading_and_trailing_whitespace():
    assert Parser().parse('  "hi"  ').value == "hi"
''',
            "gold": {"src/parser.py": PARSER_WHITESPACE_GOLD},
            "f2p": [
                "tests/test_hidden_whitespace.py::test_leading_and_trailing_whitespace"
            ],
            "p2p": [
                "tests/test_parser.py::test_existing",
                "tests/test_lexer.py::test_tokenize_string",
            ],
            "difficulty": "easy",
        },
        {
            "id": "py-bugfix-local-0002",
            "category": "bugfix-localized",
            "template": "parser",
            "repo_url": "https://github.com/example/tiny-parser",
            "issue": "tokenize() mishandles escaped quotes inside a string literal. Expected: escaped quotes are preserved in the token value.",
            "hidden_path": "tests/test_hidden_lexer_escape.py",
            "hidden": r'''\
from src.lexer import tokenize


def test_tokenize_escaped_quotes():
    tokens = tokenize(r'"a \"b\" c"')
    assert len(tokens) == 1
    assert tokens[0].value == 'a "b" c'
''',
            "gold": {"src/lexer.py": LEXER_GOLD},
            "f2p": [
                "tests/test_hidden_lexer_escape.py::test_tokenize_escaped_quotes"
            ],
            "p2p": [
                "tests/test_parser.py::test_existing",
                "tests/test_lexer.py::test_tokenize_string",
            ],
            "difficulty": "medium",
        },
        {
            "id": "py-bugfix-local-0003",
            "category": "bugfix-localized",
            "template": "config",
            "repo_url": "https://github.com/example/tiny-config",
            "issue": "parse_bool() only accepts the exact string 'true'. Expected: common truthy and falsy spellings are accepted, and invalid input raises ValueError.",
            "hidden_path": "tests/test_hidden_parse_bool.py",
            "hidden": '''\
import pytest

from src.config import parse_bool


@pytest.mark.parametrize("value", ["true", "1", "yes", "on", "TRUE"])
def test_truthy(value):
    assert parse_bool(value) is True


@pytest.mark.parametrize("value", ["false", "0", "no", "off", "FALSE"])
def test_falsy(value):
    assert parse_bool(value) is False


def test_invalid_raises():
    with pytest.raises(ValueError):
        parse_bool("maybe")
''',
            "gold": {"src/config.py": CONFIG_BOOL_GOLD},
            "f2p": [
                "tests/test_hidden_parse_bool.py::test_truthy[true]",
                "tests/test_hidden_parse_bool.py::test_truthy[1]",
                "tests/test_hidden_parse_bool.py::test_truthy[yes]",
                "tests/test_hidden_parse_bool.py::test_truthy[on]",
                "tests/test_hidden_parse_bool.py::test_truthy[TRUE]",
                "tests/test_hidden_parse_bool.py::test_falsy[false]",
                "tests/test_hidden_parse_bool.py::test_falsy[0]",
                "tests/test_hidden_parse_bool.py::test_falsy[no]",
                "tests/test_hidden_parse_bool.py::test_falsy[off]",
                "tests/test_hidden_parse_bool.py::test_falsy[FALSE]",
                "tests/test_hidden_parse_bool.py::test_invalid_raises",
            ],
            "p2p": ["tests/test_config.py::test_debug_enabled_when_env_set"],
            "difficulty": "easy",
        },
        {
            "id": "py-bugfix-cross-0001",
            "category": "bugfix-crossfile",
            "template": "text",
            "repo_url": "https://github.com/example/tiny-text",
            "issue": "preview() returns strings longer than the requested limit and never adds an ellipsis. The bug spans text.truncate and formatting.preview.",
            "hidden_path": "tests/test_hidden_preview.py",
            "hidden": '''\
from src.formatting import preview
from src.text import truncate


def test_truncate_adds_ellipsis():
    assert truncate("abcdefghij", 5) == "ab..."


def test_truncate_short_unchanged():
    assert truncate("abc", 5) == "abc"


def test_preview_uses_full_limit():
    assert preview("abcdefghij", 6) == "abc..."
''',
            "gold": {
                "src/text.py": TEXT_CROSS_GOLD,
                "src/formatting.py": TEXT_PREVIEW_GOLD,
            },
            "f2p": [
                "tests/test_hidden_preview.py::test_truncate_adds_ellipsis",
                "tests/test_hidden_preview.py::test_preview_uses_full_limit",
            ],
            "p2p": [
                "tests/test_text.py::test_truncate_basic",
                "tests/test_text.py::test_slugify_basic",
                "tests/test_text.py::test_word_count_basic",
                "tests/test_formatting.py::test_preview_basic",
            ],
            "difficulty": "medium",
        },
        {
            "id": "py-feature-0001",
            "category": "feature-add",
            "template": "parser",
            "repo_url": "https://github.com/example/tiny-parser",
            "issue": "Add Parser.parse_all(source) that parses a whitespace-separated sequence of string literals into nodes.",
            "hidden_path": "tests/test_hidden_parse_all.py",
            "hidden": '''\
import pytest

from src.parser import ParseError, Parser


def test_parse_all_multiple():
    nodes = Parser().parse_all('"a" "b"')
    assert [node.value for node in nodes] == ["a", "b"]


def test_parse_all_empty():
    assert Parser().parse_all("   ") == []


def test_parse_all_invalid():
    with pytest.raises(ParseError):
        Parser().parse_all('"a" nope')
''',
            "gold": {"src/parser.py": PARSER_PARSE_ALL_GOLD},
            "f2p": [
                "tests/test_hidden_parse_all.py::test_parse_all_multiple",
                "tests/test_hidden_parse_all.py::test_parse_all_empty",
                "tests/test_hidden_parse_all.py::test_parse_all_invalid",
            ],
            "p2p": [
                "tests/test_parser.py::test_existing",
                "tests/test_lexer.py::test_tokenize_string",
            ],
            "difficulty": "medium",
        },
        {
            "id": "py-feature-0002",
            "category": "feature-add",
            "template": "text",
            "repo_url": "https://github.com/example/tiny-text",
            "issue": "Add wrap_text(value, width) that wraps text into lines no longer than width.",
            "hidden_path": "tests/test_hidden_wrap.py",
            "hidden": '''\
from src.text import wrap_text


def test_wrap_text_splits():
    assert wrap_text("one two three four", 9) == ["one two", "three", "four"]


def test_wrap_text_short():
    assert wrap_text("abc", 10) == ["abc"]
''',
            "gold": {"src/text.py": TEXT_FEATURE_GOLD},
            "f2p": [
                "tests/test_hidden_wrap.py::test_wrap_text_splits",
                "tests/test_hidden_wrap.py::test_wrap_text_short",
            ],
            "p2p": [
                "tests/test_text.py::test_truncate_basic",
                "tests/test_text.py::test_slugify_basic",
                "tests/test_text.py::test_word_count_basic",
                "tests/test_formatting.py::test_preview_basic",
            ],
            "difficulty": "easy",
        },
        {
            "id": "py-debug-0001",
            "category": "multi-step-debug",
            "template": "parser_debug",
            "repo_url": "https://github.com/example/tiny-parser",
            "issue": "Nested quotes are truncated and trailing input is silently ignored. Both behaviors must be fixed.",
            "hidden_path": "tests/test_hidden_parser_debug.py",
            "hidden": '''\
import pytest

from src.parser import ParseError, Parser


def test_nested_quotes_are_preserved():
    assert Parser().parse("\\"a 'b' c\\"").value == "a 'b' c"


def test_trailing_input_raises():
    with pytest.raises(ParseError):
        Parser().parse('"ok" trailing')
''',
            "gold": {"src/parser.py": PARSER_DEBUG_GOLD},
            "f2p": [
                "tests/test_hidden_parser_debug.py::test_nested_quotes_are_preserved",
                "tests/test_hidden_parser_debug.py::test_trailing_input_raises",
            ],
            "p2p": [
                "tests/test_parser.py::test_existing",
                "tests/test_lexer.py::test_tokenize_string",
            ],
            "difficulty": "hard",
        },
        {
            "id": "py-debug-0002",
            "category": "multi-step-debug",
            "template": "text",
            "repo_url": "https://github.com/example/tiny-text",
            "issue": "slugify() keeps punctuation and repeated spaces; word_count() returns 1 for empty input and miscounts repeated spaces.",
            "hidden_path": "tests/test_hidden_text_debug.py",
            "hidden": '''\
from src.text import slugify, word_count


def test_slugify_strips_punctuation():
    assert slugify("Hello, World!") == "hello-world"


def test_slugify_collapses_whitespace():
    assert slugify("  A  B ") == "a-b"


def test_word_count_empty():
    assert word_count("") == 0


def test_word_count_multiple_spaces():
    assert word_count("a  b") == 2
''',
            "gold": {"src/text.py": TEXT_DEBUG_GOLD},
            "f2p": [
                "tests/test_hidden_text_debug.py::test_slugify_strips_punctuation",
                "tests/test_hidden_text_debug.py::test_slugify_collapses_whitespace",
                "tests/test_hidden_text_debug.py::test_word_count_empty",
                "tests/test_hidden_text_debug.py::test_word_count_multiple_spaces",
            ],
            "p2p": [
                "tests/test_text.py::test_truncate_basic",
                "tests/test_text.py::test_slugify_basic",
                "tests/test_text.py::test_word_count_basic",
                "tests/test_formatting.py::test_preview_basic",
            ],
            "difficulty": "hard",
        },
        {
            "id": "py-env-0001",
            "category": "env-dependency",
            "template": "config",
            "repo_url": "https://github.com/example/tiny-config",
            "issue": "app_mode() raises KeyError when APP_MODE is unset. Expected: default to 'dev'.",
            "hidden_path": "tests/test_hidden_env.py",
            "hidden": '''\
from src.config import app_mode, debug_enabled


def test_app_mode_defaults_to_dev(monkeypatch):
    monkeypatch.delenv("APP_MODE", raising=False)
    assert app_mode() == "dev"


def test_debug_disabled_by_default(monkeypatch):
    monkeypatch.delenv("APP_MODE", raising=False)
    assert debug_enabled() is False
''',
            "gold": {"src/config.py": CONFIG_ENV_GOLD},
            "f2p": [
                "tests/test_hidden_env.py::test_app_mode_defaults_to_dev",
                "tests/test_hidden_env.py::test_debug_disabled_by_default",
            ],
            "p2p": ["tests/test_config.py::test_debug_enabled_when_env_set"],
            "difficulty": "easy",
        },
    ]


def main() -> None:
    for spec in task_specs():
        task_dir = TASKS_ROOT / spec["id"]
        if task_dir.exists():
            shutil.rmtree(task_dir)
        task_dir.mkdir(parents=True)
        repo = task_dir / "repo"
        write_files(repo, repo_files(spec["template"]))
        git_init(repo)

        hidden_patch = task_dir / "patches" / f"{spec['id']}-hidden.patch"
        make_patch(
            repo,
            hidden_patch,
            lambda root, spec=spec: write_files(
                root, {spec["hidden_path"]: spec["hidden"]}
            ),
        )
        gold_patch = task_dir / "patches" / f"{spec['id']}-gold.patch"
        make_patch(
            repo,
            gold_patch,
            lambda root, spec=spec: write_files(root, spec["gold"]),
        )
        run(["git", "reset", "--hard", "-q", "HEAD"], repo)
        run(["git", "clean", "-fdq"], repo)
        shutil.rmtree(repo / ".git", ignore_errors=True)

        digest = hashlib.sha256(hidden_patch.read_bytes()).hexdigest()
        f2p = "\n".join(f"    - {node}" for node in spec["f2p"])
        p2p = "\n".join(f"    - {node}" for node in spec["p2p"])
        hard = spec["difficulty"] == "hard"
        manifest = f"""\
id: {spec['id']}
task_version: 1
category: {spec['category']}
source: synthetic
language: python
repo_url: {spec['repo_url']}
base_commit: 9f3c2a13d7
commit_date: "2026-08-14"
image: {IMAGE}
issue: |
  {spec['issue']}
setup:
  install:
    - pip install -e .
  test_cmd: python -m pytest -q
grading:
  mode: tests
  test_patch: patches/{spec['id']}-hidden.patch
  test_patch_sha256: {digest}
  fail_to_pass:
{f2p}
  pass_to_pass:
{p2p}
  allowed_paths:
    - src/**
  forbidden_paths:
    - tests/**
    - conftest.py
    - pytest.ini
budget:
  wall_seconds: {900 if hard else 600}
  max_steps: {40 if hard else 30}
  max_tokens: {200000 if hard else 150000}
  max_cost_usd: {0.75 if hard else 0.50}
difficulty: {spec['difficulty']}
holdout: false
notes: Synthetic task; hidden tests and gold patch are generated by tools/generate_tasks.py.
"""
        (task_dir / "task.yaml").write_text(manifest, encoding="utf-8", newline="\n")

    print(f"generated {len(task_specs())} tasks")


if __name__ == "__main__":
    main()