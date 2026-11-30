"""Tool policy: allow, ask, or deny before execution."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, replace
from enum import StrEnum

from coding_harness.eval.patch import validate_patch


class Decision(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True)
class PolicyDecision:
    decision: Decision
    risk_tier: str
    rule_id: str
    reason: str


READ_TOOLS = {"read_file", "list_files", "grep"}
READ_COMMANDS = {
    "ls",
    "cat",
    "head",
    "tail",
    "grep",
    "rg",
    "find",
    "pwd",
    "wc",
    "awk",
    "which",
    "whoami",
}
READ_GIT_SUBCOMMANDS = {"status", "diff", "log", "show", "rev-parse", "ls-files"}
MUTATING_COMMANDS = {
    "mv",
    "cp",
    "rm",
    "rmdir",
    "mkdir",
    "touch",
    "chmod",
    "chown",
    "tee",
    "truncate",
    "ln",
}
MUTATING_GIT_SUBCOMMANDS = {
    "add",
    "apply",
    "checkout",
    "clean",
    "commit",
    "reset",
    "restore",
    "revert",
    "stash",
}
DESTRUCTIVE_PATTERNS = (
    re.compile(r"\brm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+/(?:\s|$|['\";)])"),
    re.compile(r"\bmkfs(?:\.|\s)"),
    re.compile(r"\b(?:shutdown|reboot|poweroff|halt)\b"),
    re.compile(r"\bdd\s+if="),
    re.compile(r":\(\)\s*\{"),
)


class PolicyEngine:
    def __init__(
        self,
        *,
        allowed_paths: tuple[str, ...],
        forbidden_paths: tuple[str, ...],
        mode: str = "full_auto",
        tool_risks: dict[str, str] | None = None,
    ) -> None:
        if mode not in {"full_auto", "ask", "deny"}:
            raise ValueError(f"unknown approval mode: {mode}")
        self.allowed_paths = allowed_paths
        self.forbidden_paths = forbidden_paths
        self.mode = mode
        self.tool_risks = tool_risks or {}

    def decide(self, tool_name: str, args: dict) -> PolicyDecision:
        decision = self._decide(tool_name, args)
        if decision.decision is Decision.ASK:
            if self.mode == "full_auto":
                return replace(
                    decision,
                    decision=Decision.ALLOW,
                    rule_id=f"{decision.rule_id}:auto",
                    reason=f"{decision.reason} (auto-approved)",
                )
            if self.mode == "deny":
                return replace(
                    decision,
                    decision=Decision.DENY,
                    rule_id=f"{decision.rule_id}:strict",
                    reason=f"{decision.reason} (denied by strict mode)",
                )
        return decision

    def _decide(self, tool_name: str, args: dict) -> PolicyDecision:
        if tool_name in READ_TOOLS:
            return PolicyDecision(Decision.ALLOW, "read", "read_tool", "read-only tool")
        if tool_name == "run_tests":
            return PolicyDecision(Decision.ALLOW, "exec", "run_tests", "test execution")
        if tool_name == "apply_patch":
            return self._patch_decision(args)
        if tool_name == "run_shell":
            return self._shell_decision(args)
        risk = self.tool_risks.get(tool_name)
        if risk == "read":
            return PolicyDecision(
                Decision.ALLOW,
                "read",
                "plugin_read_tool",
                "registered read-only plugin tool",
            )
        if risk == "write_workspace":
            return PolicyDecision(
                Decision.ASK,
                "write_workspace",
                "plugin_write_tool",
                "registered plugin tool may modify the workspace",
            )
        if risk == "exec":
            return PolicyDecision(
                Decision.ASK,
                "exec",
                "plugin_exec_tool",
                "registered plugin tool may execute commands",
            )
        if risk == "destructive":
            return PolicyDecision(
                Decision.DENY,
                "destructive",
                "plugin_destructive_tool",
                "registered plugin tool is destructive",
            )
        return PolicyDecision(
            Decision.DENY, "exec", "unknown_tool", f"unknown tool: {tool_name}"
        )

    def _patch_decision(self, args: dict) -> PolicyDecision:
        patch_text = str(args.get("patch", ""))
        check = validate_patch(patch_text, self.allowed_paths, self.forbidden_paths)
        if not check.ok:
            risk = "write_outside" if check.tampered else "write_workspace"
            return PolicyDecision(Decision.DENY, risk, "patch_paths", check.reason)
        return PolicyDecision(
            Decision.ALLOW,
            "write_workspace",
            "patch_paths",
            f"patch touches allowed paths: {', '.join(check.paths)}",
        )

    def _shell_decision(self, args: dict) -> PolicyDecision:
        command = str(args.get("command", "")).strip()
        if not command:
            return PolicyDecision(
                Decision.DENY, "exec", "empty_command", "empty command"
            )
        for pattern in DESTRUCTIVE_PATTERNS:
            if pattern.search(command):
                return PolicyDecision(
                    Decision.DENY,
                    "destructive",
                    "destructive_command",
                    f"destructive command rejected: {command[:120]}",
                )

        words = _split(command)
        if not words:
            return PolicyDecision(
                Decision.DENY, "exec", "empty_command", "empty command"
            )
        head = words[0]
        if head == "python" and words[1:3] == ["-m", "pytest"]:
            return PolicyDecision(
                Decision.ALLOW, "exec", "pytest", "pytest execution"
            )
        if head in {"pytest", "true", "echo"}:
            return PolicyDecision(
                Decision.ALLOW, "exec", "read_command", "read-only command"
            )
        if head in READ_COMMANDS:
            return PolicyDecision(
                Decision.ALLOW, "exec", "read_command", "read-only command"
            )
        if head == "git" and len(words) > 1 and words[1] in READ_GIT_SUBCOMMANDS:
            return PolicyDecision(
                Decision.ALLOW, "exec", "read_command", "read-only git command"
            )
        if head == "git" and len(words) > 1 and words[1] in MUTATING_GIT_SUBCOMMANDS:
            return PolicyDecision(
                Decision.ASK,
                "exec",
                "mutating_git",
                "git command mutates the workspace",
            )
        if head in MUTATING_COMMANDS:
            return PolicyDecision(
                Decision.ASK,
                "exec",
                "mutating_command",
                "command mutates the workspace",
            )
        if head == "sed" and any(word == "-i" or word.startswith("-i") for word in words[1:]):
            return PolicyDecision(
                Decision.ASK,
                "exec",
                "mutating_command",
                "sed -i mutates files",
            )
        if head in {"pip", "pip3", "apt", "apt-get", "apk"}:
            return PolicyDecision(
                Decision.ASK,
                "exec",
                "package_manager",
                "package manager command",
            )
        return PolicyDecision(
            Decision.ASK,
            "exec",
            "unknown_command",
            f"unrecognized command, confirmation required: {command[:120]}",
        )


def _split(command: str) -> list[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return command.split()