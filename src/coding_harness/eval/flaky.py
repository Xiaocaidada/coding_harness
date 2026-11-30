"""Flaky-task and reliability analysis over evaluation result rows."""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class TaskFlakiness:
    task_id: str
    repeats: int
    resolved: int
    outcomes: tuple[str, ...]
    signatures: tuple[str, ...]
    flaky: bool


def _signature(result: dict) -> str:
    f2p = result.get("f2p", {})
    p2p = result.get("p2p", {})
    return (
        f"{result.get('outcome')}:"
        f"f2p={f2p.get('passed', 0)}/{f2p.get('total', 0)}:"
        f"p2p={p2p.get('passed', 0)}/{p2p.get('total', 0)}"
    )


def analyze_tasks(results: list[dict]) -> list[TaskFlakiness]:
    by_task: dict[str, list[dict]] = defaultdict(list)
    for result in results:
        by_task[str(result["task_id"])].append(result)
    rows: list[TaskFlakiness] = []
    for task_id, items in sorted(by_task.items()):
        items = sorted(items, key=lambda row: int(row.get("repeat", 1)))
        resolved = sum(1 for item in items if item.get("resolved"))
        repeats = len(items)
        outcomes = tuple(str(item.get("outcome", "")) for item in items)
        signatures = tuple(_signature(item) for item in items)
        rows.append(
            TaskFlakiness(
                task_id=task_id,
                repeats=repeats,
                resolved=resolved,
                outcomes=outcomes,
                signatures=signatures,
                flaky=repeats > 1 and len(set(signatures)) > 1,
            )
        )
    return rows


def infra_error_rate(results: list[dict]) -> float | None:
    if not results:
        return None
    infra = sum(1 for result in results if result.get("outcome") == "infra_error")
    return infra / len(results)


def write_flaky_json(results: list[dict], path: Path) -> None:
    tasks = analyze_tasks(results)
    payload = {
        "infra_error_rate": infra_error_rate(results),
        "flaky_tasks": [task.task_id for task in tasks if task.flaky],
        "tasks": [asdict(task) for task in tasks],
    }
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )