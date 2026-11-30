"""Pure helpers for parsing model output and collecting git/patch metadata."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def parse_action(text: str) -> dict | None:
    stripped = text.strip()
    candidates = [stripped]
    for match in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.S):
        candidates.append(match)
    depth = 0
    start: int | None = None
    for index, char in enumerate(stripped):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(stripped[start : index + 1])
                start = None
    for candidate in reversed(candidates):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and ("tool" in parsed or "final" in parsed):
            return parsed
    return None


def extract_json_object(text: str) -> dict | None:
    stripped = text.strip()
    candidates = [stripped]
    for match in re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.S):
        candidates.append(match)
    depth = 0
    start: int | None = None
    for index, char in enumerate(stripped):
        if char == "{":
            if depth == 0:
                start = index
            depth += 1
        elif char == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(stripped[start : index + 1])
                start = None
    for candidate in reversed(candidates):
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def unwrap_args(args: object) -> dict:
    if not isinstance(args, dict):
        return {}
    if len(args) == 1:
        key, value = next(iter(args.items()))
        if key in {"args", "arguments"} and isinstance(value, dict):
            return value
    return args


def _git_info(workspace: Path) -> tuple[str, str]:
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return (
        branch.stdout.strip() if branch.returncode == 0 else "unknown",
        commit.stdout.strip() if commit.returncode == 0 else "unknown",
    )


def _patch_files(patch_text: str) -> list[dict]:
    stats: dict[str, dict] = {}
    current: str | None = None
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:].strip()
            stats[current] = {"path": current, "added": 0, "removed": 0}
        elif current is not None and line.startswith("+") and not line.startswith("+++"):
            stats[current]["added"] += 1
        elif current is not None and line.startswith("-") and not line.startswith("---"):
            stats[current]["removed"] += 1
    return list(stats.values())


@dataclass(frozen=True)
class ActionParse:
    """One model response reduced to calls, a final answer, or a parse failure."""

    calls: tuple[tuple[str, str, dict], ...] = ()
    final_text: str | None = None
    empty: bool = False
    invalid: bool = False


def parse_model_output(
    content: str,
    native: bool,
    tool_calls: list[dict] | None,
    step: int,
) -> ActionParse:
    """Normalize native tool calls and text JSON actions without side effects."""
    if native:
        if tool_calls:
            return ActionParse(
                calls=tuple(
                    (
                        call["call_id"],
                        call["name"],
                        unwrap_args(call["args"]),
                    )
                    for call in tool_calls
                )
            )
        action = parse_action(content)
        if action is not None:
            if "final" in action:
                return ActionParse(final_text=str(action["final"]))
            return ActionParse(
                calls=(
                    (
                        f"call_{step}",
                        str(action.get("tool", "")),
                        unwrap_args(action.get("args") or {}),
                    ),
                )
            )
        if content.strip():
            return ActionParse(final_text=content.strip())
        return ActionParse(empty=True)

    action = parse_action(content)
    if action is None:
        return ActionParse(invalid=True)
    if "final" in action:
        return ActionParse(final_text=str(action["final"]))
    return ActionParse(
        calls=(
            (
                f"call_{step}",
                str(action.get("tool", "")),
                unwrap_args(action.get("args") or {}),
            ),
        )
    )