"""Workspace preparation, git snapshotting, and patch capture."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from hashlib import sha256
from pathlib import Path

from .models import Task


class WorkspaceError(RuntimeError):
    pass


def _clear_readonly(func, path: str, _exc: object) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def safe_rmtree(path: Path) -> None:
    """Remove a tree even when git objects are read-only on Windows."""
    if path.exists():
        shutil.rmtree(path, onexc=_clear_readonly)


def _run(args: list[str], cwd: Path, *, check: bool = True) -> subprocess.CompletedProcess:
    completed = subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and completed.returncode != 0:
        raise WorkspaceError(
            f"{' '.join(args)} failed in {cwd}: {completed.stderr.strip()}"
        )
    return completed


def init_git(workspace: Path) -> None:
    git_dir = workspace / ".git"
    if git_dir.exists():
        safe_rmtree(git_dir)
    _run(["git", "init", "-q"], workspace)
    _run(["git", "config", "user.email", "eval@example.com"], workspace)
    _run(["git", "config", "user.name", "eval"], workspace)
    exclude = workspace / ".git" / "info" / "exclude"
    exclude.write_text(
        ".harness/\n__pycache__/\n*.pyc\n.pytest_cache/\n.venv/\n",
        encoding="utf-8",
        newline="\n",
    )
    _run(["git", "add", "-A"], workspace)
    _run(["git", "commit", "-qm", "base"], workspace)


def copy_repo(task: Task, destination: Path) -> Path:
    if destination.exists():
        safe_rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    if task.local_repo is not None:
        shutil.copytree(
            task.local_repo,
            destination,
            ignore=shutil.ignore_patterns(".git"),
        )
    else:
        _run(
            ["git", "clone", "--quiet", task.repo_url, str(destination)],
            destination.parent,
        )
        _run(["git", "checkout", "--quiet", task.base_commit], destination)
        safe_rmtree(destination / ".git")

    init_git(destination)
    return destination


def capture_patch(workspace: Path) -> str:
    _run(["git", "add", "-A"], workspace)
    completed = _run(["git", "diff", "--cached", "--binary", "HEAD"], workspace)
    return completed.stdout or ""


def remove_harness_dir(workspace: Path) -> None:
    safe_rmtree(workspace / ".harness")


def fs_snapshot_sha(workspace: Path) -> str:
    digest = sha256()
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(workspace).as_posix()
        if relative.startswith(".git/") or relative.startswith(".harness/"):
            continue
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()