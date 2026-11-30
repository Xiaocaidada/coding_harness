"""Baseline tools: host-side file tools, container-side execution."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from coding_harness.eval.agents.entry import apply_unified_diff
from coding_harness.eval.patch import parse_patch_paths, validate_patch
from coding_harness.eval.sandbox import DockerSandbox

SKIP_DIRS = {".git", ".harness", "__pycache__", ".pytest_cache", ".venv"}
MAX_READ_CHARS = 12_000
MAX_EXEC_CHARS = 8_000

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read lines from a text file in the repository.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files under a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "depth": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search file contents with a regular expression.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "apply_patch",
            "description": "Apply a unified diff with ---/+++ headers. Do not use *** Begin Patch.",
            "parameters": {
                "type": "object",
                "properties": {"patch": {"type": "string"}},
                "required": ["patch"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Run pytest, optionally for one target.",
            "parameters": {
                "type": "object",
                "properties": {"target": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Run a shell command inside the sandbox.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
]


@dataclass(frozen=True)
class ToolResult:
    name: str
    ok: bool
    output: str
    exit_code: int | None
    duration_ms: int
    risk_tier: str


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


class BaselineTools:
    def __init__(
        self,
        workspace: Path,
        sandbox: DockerSandbox,
        container_id: str,
    ) -> None:
        self.workspace = workspace.resolve()
        self.sandbox = sandbox
        self.container_id = container_id

    def _resolve(self, relative: str) -> Path:
        candidate = (self.workspace / relative).resolve()
        if candidate != self.workspace and self.workspace not in candidate.parents:
            raise ValueError(f"path escapes workspace: {relative}")
        return candidate

    def execute(self, name: str, args: dict) -> ToolResult:
        started = time.monotonic()
        risk = "read"
        try:
            if name == "read_file":
                output, exit_code = self._read_file(args)
            elif name == "list_files":
                output, exit_code = self._list_files(args)
            elif name == "grep":
                output, exit_code = self._grep(args)
            elif name == "apply_patch":
                risk = "write_workspace"
                output, exit_code = self._apply_patch(args)
            elif name == "run_tests":
                risk = "exec"
                output, exit_code = self._run_tests(args)
            elif name == "run_shell":
                risk = "exec"
                output, exit_code = self._run_shell(args)
            else:
                return ToolResult(
                    name=name,
                    ok=False,
                    output=f"unknown tool: {name}",
                    exit_code=None,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    risk_tier="read",
                )
            return ToolResult(
                name=name,
                ok=exit_code == 0,
                output=output,
                exit_code=exit_code,
                duration_ms=int((time.monotonic() - started) * 1000),
                risk_tier=risk,
            )
        except Exception as exc:  # noqa: BLE001 - tool errors are data for the model
            return ToolResult(
                name=name,
                ok=False,
                output=f"{type(exc).__name__}: {exc}",
                exit_code=None,
                duration_ms=int((time.monotonic() - started) * 1000),
                risk_tier=risk,
            )

    def _read_file(self, args: dict) -> tuple[str, int]:
        relative = str(args["path"])
        offset = max(0, int(args.get("offset", 0)))
        limit = max(1, min(2_000, int(args.get("limit", 200))))
        path = self._resolve(relative)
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

    def _list_files(self, args: dict) -> tuple[str, int]:
        relative = str(args.get("path", "."))
        depth = max(1, min(5, int(args.get("depth", 2))))
        root = self._resolve(relative)
        if not root.is_dir():
            return f"not a directory: {relative}", 1
        base_depth = len(root.relative_to(self.workspace).parts)
        entries: list[str] = []
        for path in sorted(root.rglob("*")):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            try:
                relative_path = path.relative_to(self.workspace)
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

    def _grep(self, args: dict) -> tuple[str, int]:
        pattern = str(args["pattern"])
        relative = str(args.get("path", "."))
        root = self._resolve(relative)
        regex = re.compile(pattern)
        matches: list[str] = []
        files = [root] if root.is_file() else sorted(root.rglob("*"))
        for path in files:
            if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.stat().st_size > 400_000:
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for line_number, line in enumerate(content.splitlines(), 1):
                if regex.search(line):
                    relative_path = path.relative_to(self.workspace).as_posix()
                    matches.append(f"{relative_path}:{line_number}: {line[:200]}")
                    if len(matches) >= 50:
                        return "\n".join(matches), 0
        return "\n".join(matches) or "(no matches)", 0

    def _apply_patch(self, args: dict) -> tuple[str, int]:
        patch_text = str(args["patch"])
        check = validate_patch(patch_text, ("**",), ())
        if not check.ok:
            return f"patch rejected: {check.reason}", 1
        for relative in parse_patch_paths(patch_text):
            self._resolve(relative)
        apply_unified_diff(self.workspace, patch_text)
        return f"applied patch to {len(check.paths)} file(s): {', '.join(check.paths)}", 0

    def _run_tests(self, args: dict) -> tuple[str, int]:
        target = str(args.get("target", "")).strip()
        command = "python -m pytest -q"
        if target:
            command += " " + target
        result = self.sandbox.exec_in(self.container_id, command, timeout=180)
        return self._exec_output(result), result.returncode

    def _run_shell(self, args: dict) -> tuple[str, int]:
        command = str(args["command"])
        result = self.sandbox.exec_in(self.container_id, command, timeout=120)
        return self._exec_output(result), result.returncode

    def _exec_output(self, result) -> str:
        if result.timed_out:
            return "command timed out"
        output = result.stdout
        if result.stderr:
            output += "\n[stderr]\n" + result.stderr
        if len(output) > MAX_EXEC_CHARS:
            output = output[:MAX_EXEC_CHARS] + "\n[TRUNCATED output]"
        return output or "(no output)"