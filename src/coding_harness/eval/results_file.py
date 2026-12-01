"""Atomic read/write helpers for ``results.jsonl``."""

from __future__ import annotations

import json
import os
from pathlib import Path


def verify_results_file(path: Path, expected_rows: int) -> None:
    """Fail loudly if a results file is truncated, padded, or unparsable."""
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise RuntimeError(f"{path}: contains NUL bytes")
    lines = raw.splitlines()
    if len(lines) != expected_rows:
        raise RuntimeError(
            f"{path}: expected {expected_rows} rows, found {len(lines)}"
        )
    for index, line in enumerate(lines, 1):
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"{path}: row {index} is not valid JSON: {exc}"
            ) from exc
        if not isinstance(row, dict) or "run_id" not in row or "task_id" not in row:
            raise RuntimeError(f"{path}: row {index} is not a result object")


def write_results_file(path: Path, results: list[dict]) -> None:
    partial_path = path.with_name(f".{path.name}.tmp")
    with partial_path.open("w", encoding="utf-8", newline="\n") as handle:
        for result in results:
            handle.write(json.dumps(result, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    verify_results_file(partial_path, len(results))
    os.replace(partial_path, path)


def load_results_file(path: Path) -> list[dict]:
    if not path.exists():
        return []
    raw = path.read_bytes()
    if b"\x00" in raw:
        raise RuntimeError(f"{path}: contains NUL bytes")
    rows = []
    for index, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"{path}: row {index} is not valid JSON: {exc}"
            ) from exc
        if not isinstance(row, dict) or "task_id" not in row or "repeat" not in row:
            raise RuntimeError(f"{path}: row {index} is not a result object")
        rows.append(row)
    return rows