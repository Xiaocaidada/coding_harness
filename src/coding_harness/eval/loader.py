"""Load and validate evaluation task manifests."""

from __future__ import annotations

import json
import os
from hashlib import sha256
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .models import Budget, Grading, Setup, Task

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SCHEMA = REPO_ROOT / "docs" / "schemas" / "task.schema.json"


class TaskError(ValueError):
    """Raised when a task manifest is invalid or inconsistent."""


def _load_schema(schema_path: Path) -> dict[str, Any]:
    return json.loads(schema_path.read_text(encoding="utf-8"))


def load_task(path: Path, schema_path: Path | None = None) -> Task:
    manifest_path = path / "task.yaml" if path.is_dir() else path
    task_root = manifest_path.parent
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TaskError(f"{manifest_path}: manifest must be a mapping")

    schema = _load_schema(schema_path or DEFAULT_SCHEMA)
    errors = sorted(
        Draft202012Validator(schema).iter_errors(raw),
        key=lambda error: list(error.path),
    )
    if errors:
        details = "; ".join(
            f"{'/'.join(map(str, error.path))}: {error.message}"
            for error in errors[:5]
        )
        raise TaskError(f"{manifest_path}: {details}")

    grading_raw = raw["grading"]
    test_patch: Path | None = None
    if grading_raw.get("test_patch"):
        test_patch = (task_root / grading_raw["test_patch"]).resolve()
        if not test_patch.is_file():
            raise TaskError(f"{manifest_path}: test_patch not found: {test_patch}")
        actual = sha256(test_patch.read_bytes()).hexdigest()
        expected = grading_raw["test_patch_sha256"]
        if actual != expected:
            raise TaskError(
                f"{manifest_path}: test_patch_sha256 mismatch "
                f"(expected {expected}, got {actual})"
            )

    mutants = tuple((task_root / entry).resolve() for entry in grading_raw.get("mutants", []))
    for mutant in mutants:
        if not mutant.is_file():
            raise TaskError(f"{manifest_path}: mutant not found: {mutant}")

    pass_to_pass_raw = grading_raw["pass_to_pass"]
    pass_to_pass: tuple[str, ...] | str
    if isinstance(pass_to_pass_raw, str):
        pass_to_pass = pass_to_pass_raw
    else:
        pass_to_pass = tuple(pass_to_pass_raw)

    return Task(
        id=raw["id"],
        version=raw["task_version"],
        category=raw["category"],
        source=raw["source"],
        language=raw["language"],
        repo_url=raw["repo_url"],
        base_commit=raw["base_commit"],
        commit_date=raw["commit_date"],
        image=os.environ.get("HARNESS_EVAL_IMAGE", "").strip()
        or raw["image"],
        issue=raw["issue"],
        setup=Setup(
            install=tuple(raw["setup"]["install"]),
            test_cmd=raw["setup"]["test_cmd"],
        ),
        grading=Grading(
            mode=grading_raw["mode"],
            pass_to_pass=pass_to_pass,
            allowed_paths=tuple(grading_raw["allowed_paths"]),
            forbidden_paths=tuple(grading_raw["forbidden_paths"]),
            test_patch=test_patch,
            test_patch_sha256=grading_raw.get("test_patch_sha256"),
            fail_to_pass=tuple(grading_raw.get("fail_to_pass", [])),
            expected_answers=tuple(grading_raw.get("expected_answers", [])),
            mutants=mutants,
            mutation_threshold=grading_raw.get("mutation_threshold"),
        ),
        budget=Budget(**raw["budget"]),
        difficulty=raw["difficulty"],
        holdout=raw["holdout"],
        root=task_root,
        raw=raw,
    )


def discover_tasks(root: Path, schema_path: Path | None = None) -> list[Task]:
    manifests = sorted(root.glob("**/task.yaml"))
    return [load_task(manifest, schema_path) for manifest in manifests]


def select_split(tasks: list[Task], split: str) -> list[Task]:
    if split == "all":
        return tasks
    if split == "dev":
        return [task for task in tasks if not task.holdout]
    if split == "holdout":
        return [task for task in tasks if task.holdout]
    raise ValueError(f"unknown split: {split}")