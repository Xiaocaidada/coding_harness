"""JSON-safe task snapshots for durable session metadata."""

from __future__ import annotations

from pathlib import Path

from coding_harness.eval.models import Budget, Grading, Setup, Task


def snapshot_task(task: Task) -> dict:
    pass_to_pass = task.grading.pass_to_pass
    return {
        "id": task.id,
        "version": task.version,
        "category": task.category,
        "source": task.source,
        "language": task.language,
        "repo_url": task.repo_url,
        "base_commit": task.base_commit,
        "commit_date": task.commit_date,
        "image": task.image,
        "issue": task.issue,
        "setup": {
            "install": list(task.setup.install),
            "test_cmd": task.setup.test_cmd,
        },
        "grading": {
            "mode": task.grading.mode,
            "pass_to_pass": list(pass_to_pass)
            if isinstance(pass_to_pass, tuple)
            else pass_to_pass,
            "allowed_paths": list(task.grading.allowed_paths),
            "forbidden_paths": list(task.grading.forbidden_paths),
            "fail_to_pass": list(task.grading.fail_to_pass),
            "expected_answers": list(task.grading.expected_answers),
            "mutation_threshold": task.grading.mutation_threshold,
        },
        "budget": {
            "wall_seconds": task.budget.wall_seconds,
            "max_steps": task.budget.max_steps,
            "max_tokens": task.budget.max_tokens,
            "max_cost_usd": task.budget.max_cost_usd,
        },
        "difficulty": task.difficulty,
        "holdout": task.holdout,
        "root": str(task.root),
    }


def task_from_snapshot(data: dict) -> Task:
    grading = data["grading"]
    pass_to_pass = grading["pass_to_pass"]
    if isinstance(pass_to_pass, list):
        pass_to_pass = tuple(pass_to_pass)
    return Task(
        id=str(data["id"]),
        version=int(data["version"]),
        category=str(data["category"]),
        source=str(data["source"]),
        language=str(data["language"]),
        repo_url=str(data["repo_url"]),
        base_commit=str(data["base_commit"]),
        commit_date=str(data["commit_date"]),
        image=str(data["image"]),
        issue=str(data["issue"]),
        setup=Setup(
            install=tuple(data["setup"]["install"]),
            test_cmd=str(data["setup"]["test_cmd"]),
        ),
        grading=Grading(
            mode=str(grading["mode"]),
            pass_to_pass=pass_to_pass,
            allowed_paths=tuple(grading["allowed_paths"]),
            forbidden_paths=tuple(grading["forbidden_paths"]),
            fail_to_pass=tuple(grading.get("fail_to_pass", [])),
            expected_answers=tuple(grading.get("expected_answers", [])),
            mutation_threshold=grading.get("mutation_threshold"),
        ),
        budget=Budget(
            wall_seconds=int(data["budget"]["wall_seconds"]),
            max_steps=int(data["budget"]["max_steps"]),
            max_tokens=int(data["budget"]["max_tokens"]),
            max_cost_usd=float(data["budget"]["max_cost_usd"]),
        ),
        difficulty=str(data["difficulty"]),
        holdout=bool(data["holdout"]),
        root=Path(data["root"]),
        raw={"restored": True},
    )