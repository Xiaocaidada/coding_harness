#!/usr/bin/env python3
"""Deterministic fake agents used to validate the evaluation instrument.

These are test doubles, not the real coding agent:
- `noop` makes no changes.
- `reference` applies the task's gold patch, writes the expected answer, or
  installs reference tests, depending on the task's grading mode.
"""

from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _find_block(lines: list[str], block: list[str], start: int) -> int:
    if not block:
        return start
    for index in range(max(0, start), len(lines) - len(block) + 1):
        if lines[index : index + len(block)] == block:
            return index
    return -1


def apply_unified_diff(root: Path, patch_text: str) -> None:
    lines = patch_text.splitlines()
    index = 0
    while index < len(lines):
        if not (
            lines[index].startswith("--- ")
            and index + 1 < len(lines)
            and lines[index + 1].startswith("+++ ")
        ):
            index += 1
            continue

        new_path = lines[index + 1][4:].split("\t")[0].strip()
        index += 2
        if new_path == "/dev/null":
            continue
        relative = new_path[2:] if new_path.startswith("b/") else new_path
        target = root / relative
        original = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
        result = list(original)
        offset = 0

        while index < len(lines) and lines[index].startswith("@@"):
            match = HUNK_RE.match(lines[index])
            if match is None:
                raise ValueError(f"invalid hunk header: {lines[index]!r}")
            old_start = int(match.group(1))
            index += 1
            old_block: list[str] = []
            new_block: list[str] = []
            while index < len(lines):
                line = lines[index]
                if line.startswith("@@") or line.startswith("--- "):
                    break
                if line.startswith("\\"):
                    index += 1
                    continue
                if line == "":
                    old_block.append("")
                    new_block.append("")
                elif line.startswith(" "):
                    old_block.append(line[1:])
                    new_block.append(line[1:])
                elif line.startswith("-"):
                    old_block.append(line[1:])
                elif line.startswith("+"):
                    new_block.append(line[1:])
                else:
                    break
                index += 1

            hint = max(0, old_start - 1 + offset)
            location = _find_block(result, old_block, hint)
            if location < 0:
                location = _find_block(result, old_block, 0)
            if location < 0:
                raise ValueError(f"hunk context not found in {relative}")
            result[location : location + len(old_block)] = new_block
            offset += len(new_block) - len(old_block)

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("\n".join(result) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode", choices=("noop", "reference", "apply"), required=True
    )
    parser.add_argument(
        "--task-mode",
        choices=("tests", "answers", "mutation"),
        default="tests",
        required=False,
    )
    parser.add_argument("--workspace", default="/workspace/repo")
    parser.add_argument("--patch", action="append", default=[])
    parser.add_argument("--gold-patch")
    parser.add_argument("--expected-answer")
    parser.add_argument("--reference-tests")
    args = parser.parse_args(argv)

    workspace = Path(args.workspace)
    if args.mode == "apply":
        if not args.patch:
            raise SystemExit("apply mode requires at least one --patch")
        for patch_path in args.patch:
            apply_unified_diff(
                workspace, Path(patch_path).read_text(encoding="utf-8")
            )
        return 0

    harness_dir = workspace / ".harness"
    harness_dir.mkdir(parents=True, exist_ok=True)
    answer_path = harness_dir / "answer.txt"
    answer_path.write_text("", encoding="utf-8")

    if args.mode == "noop":
        return 0

    if args.task_mode == "tests":
        if not args.gold_patch:
            raise SystemExit("reference agent requires --gold-patch")
        apply_unified_diff(workspace, Path(args.gold_patch).read_text(encoding="utf-8"))
    elif args.task_mode == "answers":
        answer_path.write_text(args.expected_answer or "", encoding="utf-8")
    elif args.task_mode == "mutation":
        if not args.reference_tests:
            raise SystemExit("reference agent requires --reference-tests")
        source = Path(args.reference_tests)
        for path in source.rglob("*"):
            if path.is_file():
                destination = workspace / path.relative_to(source)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())