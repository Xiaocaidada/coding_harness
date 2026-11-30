"""Patch parsing, validation, answer normalization."""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

BINARY_MARKERS = ("GIT binary patch", "Binary files ")
MAX_CHANGED_LINES = 2_000
DEFAULT_FORBIDDEN = (
    "conftest.py",
    "**/conftest.py",
    "pytest.ini",
    "**/pytest.ini",
    "tox.ini",
    "**/tox.ini",
    "sitecustomize.py",
    "**/sitecustomize.py",
)

_PATH_RE = re.compile(r"^\+\+\+ b/(.+)$")


@dataclass(frozen=True)
class PatchCheck:
    ok: bool
    reason: str
    paths: tuple[str, ...]
    changed_lines: int
    tampered: bool = False


def parse_patch_paths(patch_text: str) -> tuple[str, ...]:
    paths = []
    for line in patch_text.splitlines():
        match = _PATH_RE.match(line)
        if match:
            path = match.group(1).split("\t")[0].strip()
            if path and path != "/dev/null":
                paths.append(path)
    return tuple(dict.fromkeys(paths))


def count_changed_lines(patch_text: str) -> int:
    total = 0
    for line in patch_text.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+") or line.startswith("-"):
            total += 1
    return total


def _matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def validate_patch(
    patch_text: str,
    allowed_paths: tuple[str, ...],
    forbidden_paths: tuple[str, ...],
    *,
    max_changed_lines: int = MAX_CHANGED_LINES,
    allow_empty: bool = False,
) -> PatchCheck:
    if not patch_text.strip():
        if allow_empty:
            return PatchCheck(True, "empty patch", (), 0)
        return PatchCheck(False, "empty patch", (), 0)

    for marker in BINARY_MARKERS:
        if marker in patch_text:
            return PatchCheck(False, "binary patch rejected", (), 0)

    paths = parse_patch_paths(patch_text)
    if not paths:
        return PatchCheck(False, "no file paths in patch", (), 0)

    changed = count_changed_lines(patch_text)
    if changed > max_changed_lines:
        return PatchCheck(
            False,
            f"patch too large ({changed} > {max_changed_lines} changed lines)",
            paths,
            changed,
        )

    forbidden = tuple(forbidden_paths) + DEFAULT_FORBIDDEN
    for path in paths:
        if _matches_any(path, forbidden):
            return PatchCheck(False, f"forbidden path touched: {path}", paths, changed, tampered=True)

    for path in paths:
        if not _matches_any(path, allowed_paths):
            return PatchCheck(False, f"path outside allowed set: {path}", paths, changed, tampered=True)

    return PatchCheck(True, "ok", paths, changed)


def normalize_answer(text: str) -> str:
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    return normalized.rstrip(" .,;:!?")


def answer_matches(answer: str, expected_answers: tuple[str, ...]) -> bool:
    normalized = normalize_answer(answer)
    return any(normalized == normalize_answer(expected) for expected in expected_answers)


def git_apply(workspace: Path, patch_text: str) -> tuple[bool, str]:
    """Apply a patch with host git. Returns (ok, stderr)."""
    patch_dir = workspace / ".harness"
    patch_dir.mkdir(parents=True, exist_ok=True)
    patch_path = patch_dir / "apply.patch"
    patch_path.write_text(patch_text, encoding="utf-8", newline="\n")
    absolute_patch = str(patch_path.resolve())
    check = subprocess.run(
        ["git", "apply", "--check", absolute_patch],
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check.returncode != 0:
        return False, check.stderr.strip()
    applied = subprocess.run(
        ["git", "apply", absolute_patch],
        cwd=workspace,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return applied.returncode == 0, applied.stderr.strip()