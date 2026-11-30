"""Baseline tools built on the shared tool registry."""

from __future__ import annotations

import re
import time
from pathlib import Path

from coding_harness.eval.agents.entry import apply_unified_diff
from coding_harness.eval.patch import parse_patch_paths, validate_patch
from coding_harness.eval.sandbox import DockerSandbox

from .prompts import TOOL_SPECS
from .tool_registry import (
    PluginLoadResult,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    load_plugins,
)

SKIP_DIRS = {".git", ".harness", "__pycache__", ".pytest_cache", ".venv"}
MAX_READ_CHARS = 12_000
MAX_EXEC_CHARS = 8_000

_READ_FILE_PARAMS = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "offset": {"type": "integer"},
        "limit": {"type": "integer"},
    },
    "required": ["path"],
}
_LIST_FILES_PARAMS = {
    "type": "object",
    "properties": {
        "path": {"type": "string"},
        "depth": {"type": "integer"},
    },
}
_GREP_PARAMS = {
    "type": "object",
    "properties": {
        "pattern": {"type": "string"},
        "path": {"type": "string"},
    },
    "required": ["pattern"],
}
_APPLY_PATCH_PARAMS = {
    "type": "object",
    "properties": {"patch": {"type": "string"}},
    "required": ["patch"],
}
_RUN_TESTS_PARAMS = {
    "type": "object",
    "properties": {"target": {"type": "string"}},
}
_RUN_SHELL_PARAMS = {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
}


def _resolve(workspace: Path, relative: str) -> Path:
    candidate = (workspace / relative).resolve()
    if candidate != workspace and workspace not in candidate.parents:
        raise ValueError(f"path escapes workspace: {relative}")
    return candidate


def _timed(name: str, risk_tier: str, operation) -> ToolResult:
    started = time.monotonic()
    try:
        output, exit_code = operation()
        return ToolResult(
            name=name,
            ok=exit_code == 0,
            output=output,
            exit_code=exit_code,
            duration_ms=int((time.monotonic() - started) * 1000),
            risk_tier=risk_tier,
        )
    except Exception as exc:  # noqa: BLE001 - tool errors are data for the model
        return ToolResult(
            name=name,
            ok=False,
            output=f"{type(exc).__name__}: {exc}",
            exit_code=None,
            duration_ms=int((time.monotonic() - started) * 1000),
            risk_tier=risk_tier,
        )


def build_repo_map(workspace: Path, max_entries: int = 200) -> str:
    entries: list[str] = []
    for path in sorted(workspace.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        relative = path.relative_to(workspace).as_posix()
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        entries.append(f"{relative} ({size} bytes)")
        if len(entries) >= max_entries:
            entries.append("... truncated")
            break
    return "\n".join(entries)


def _read_file_impl(context: ToolContext, args: dict) -> tuple[str, int]:
    relative = str(args["path"])
    offset = max(0, int(args.get("offset", 0)))
    limit = max(1, min(2_000, int(args.get("limit", 200))))
    path = _resolve(context.workspace, relative)
    if not path.is_file():
        return f"not a file: {relative}", 1
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    selected = lines[offset : offset + limit]
    numbered = [
        f"{index + offset + 1:5d}\t{line}"
        for index, line in enumerate(selected)
    ]
    output = "\n".join(numbered)
    if offset + limit < len(lines):
        output += (
            f"\n[TRUNCATED: showing lines {offset + 1}-{offset + len(selected)} "
            f"of {len(lines)}. Use read_file(offset={offset + limit}).]"
        )
    return output[:MAX_READ_CHARS], 0


def _read_file(context: ToolContext, args: dict) -> ToolResult:
    return _timed(
        "read_file", "read", lambda: _read_file_impl(context, args)
    )


def _list_files_impl(context: ToolContext, args: dict) -> tuple[str, int]:
    relative = str(args.get("path", "."))
    depth = max(1, min(5, int(args.get("depth", 2))))
    root = _resolve(context.workspace, relative)
    if not root.is_dir():
        return f"not a directory: {relative}", 1
    base_depth = len(root.relative_to(context.workspace).parts)
    entries: list[str] = []
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            relative_path = path.relative_to(context.workspace)
        except ValueError:
            continue
        if len(relative_path.parts) - base_depth > depth:
            continue
        suffix = "/" if path.is_dir() else ""
        entries.append(relative_path.as_posix() + suffix)
        if len(entries) >= 300:
            entries.append("... truncated")
            break
    return "\n".join(entries) or "(empty)", 0


def _list_files(context: ToolContext, args: dict) -> ToolResult:
    return _timed(
        "list_files", "read", lambda: _list_files_impl(context, args)
    )


def _grep_impl(context: ToolContext, args: dict) -> tuple[str, int]:
    pattern = str(args["pattern"])
    relative = str(args.get("path", "."))
    root = _resolve(context.workspace, relative)
    regex = re.compile(pattern)
    matches: list[str] = []
    files = [root] if root.is_file() else sorted(root.rglob("*"))
    for path in files:
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            if path.stat().st_size > 400_000:
                continue
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for line_number, line in enumerate(content.splitlines(), 1):
            if regex.search(line):
                relative_path = path.relative_to(context.workspace).as_posix()
                matches.append(f"{relative_path}:{line_number}: {line[:200]}")
                if len(matches) >= 50:
                    return "\n".join(matches), 0
    return "\n".join(matches) or "(no matches)", 0


def _grep(context: ToolContext, args: dict) -> ToolResult:
    return _timed("grep", "read", lambda: _grep_impl(context, args))


def _apply_patch_impl(context: ToolContext, args: dict) -> tuple[str, int]:
    patch_text = str(args["patch"])
    check = validate_patch(patch_text, ("**",), ())
    if not check.ok:
        return f"patch rejected: {check.reason}", 1
    for relative in parse_patch_paths(patch_text):
        _resolve(context.workspace, relative)
    apply_unified_diff(context.workspace, patch_text)
    return (
        f"applied patch to {len(check.paths)} file(s): "
        f"{', '.join(check.paths)}",
        0,
    )


def _apply_patch(context: ToolContext, args: dict) -> ToolResult:
    return _timed(
        "apply_patch",
        "write_workspace",
        lambda: _apply_patch_impl(context, args),
    )


def _exec_output(result) -> str:
    if result.timed_out:
        return "command timed out"
    output = result.stdout
    if result.stderr:
        output += "\n[stderr]\n" + result.stderr
    if len(output) > MAX_EXEC_CHARS:
        output = output[:MAX_EXEC_CHARS] + "\n[TRUNCATED output]"
    return output or "(no output)"


def _run_tests_impl(context: ToolContext, args: dict) -> tuple[str, int]:
    target = str(args.get("target", "")).strip()
    command = "python -m pytest -q"
    if target:
        command += " " + target
    result = context.sandbox.exec_in(
        context.container_id, command, timeout=180
    )
    return _exec_output(result), result.returncode


def _run_tests(context: ToolContext, args: dict) -> ToolResult:
    return _timed(
        "run_tests", "exec", lambda: _run_tests_impl(context, args)
    )


def _run_shell_impl(context: ToolContext, args: dict) -> tuple[str, int]:
    command = str(args["command"])
    result = context.sandbox.exec_in(
        context.container_id, command, timeout=120
    )
    return _exec_output(result), result.returncode


def _run_shell(context: ToolContext, args: dict) -> ToolResult:
    return _timed(
        "run_shell", "exec", lambda: _run_shell_impl(context, args)
    )


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for spec in (
        ToolSpec(
            "read_file",
            "Read lines from a text file in the repository.",
            _READ_FILE_PARAMS,
            "read",
            _read_file,
        ),
        ToolSpec(
            "list_files",
            "List files under a directory.",
            _LIST_FILES_PARAMS,
            "read",
            _list_files,
        ),
        ToolSpec(
            "grep",
            "Search file contents with a regular expression.",
            _GREP_PARAMS,
            "read",
            _grep,
        ),
        ToolSpec(
            "apply_patch",
            "Apply a unified diff with ---/+++ headers. Do not use *** Begin Patch.",
            _APPLY_PATCH_PARAMS,
            "write_workspace",
            _apply_patch,
        ),
        ToolSpec(
            "run_tests",
            "Run pytest, optionally for one target.",
            _RUN_TESTS_PARAMS,
            "exec",
            _run_tests,
        ),
        ToolSpec(
            "run_shell",
            "Run a shell command inside the sandbox.",
            _RUN_SHELL_PARAMS,
            "exec",
            _run_shell,
        ),
    ):
        registry.register(spec)
    return registry


TOOL_SCHEMAS = build_default_registry().schemas()


class BaselineTools:
    """Compatibility facade over a per-session tool registry."""

    def __init__(
        self,
        workspace: Path,
        sandbox: DockerSandbox,
        container_id: str,
        *,
        session_id: str = "",
        registry: ToolRegistry | None = None,
        load_plugins_enabled: bool = True,
    ) -> None:
        self.workspace = workspace.resolve()
        self.sandbox = sandbox
        self.container_id = container_id
        self.context = ToolContext(
            workspace=self.workspace,
            sandbox=sandbox,
            container_id=container_id,
            session_id=session_id,
        )
        self.registry = registry or build_default_registry()
        self.plugin_result = PluginLoadResult()
        if registry is None and load_plugins_enabled:
            self.plugin_result = load_plugins(self.registry)

    @property
    def plugin_errors(self) -> tuple[str, ...]:
        return self.plugin_result.errors

    def execute(self, name: str, args: dict) -> ToolResult:
        return self.registry.dispatch(name, self.context, args)

    def risk_map(self) -> dict[str, str]:
        return self.registry.risk_map()

    def schemas(self) -> list[dict]:
        return self.registry.schemas()

    def prompt_text(self) -> str:
        builtin_names = {
            entry["function"]["name"] for entry in TOOL_SCHEMAS
        }
        return self.registry.prompt_text(TOOL_SPECS, builtin_names)