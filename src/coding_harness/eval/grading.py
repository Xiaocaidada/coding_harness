"""Grading modes: tests, answers, mutation."""

from __future__ import annotations

import shlex
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .models import Outcome, Task
from .patch import answer_matches, validate_patch
from .sandbox import DockerSandbox
from .workspace import copy_repo, init_git, safe_rmtree

_AGENT_DIR = Path(__file__).resolve().parent / "agents"


@dataclass(frozen=True)
class GradeResult:
    outcome: Outcome
    resolved: bool
    f2p_passed: int = 0
    f2p_total: int = 0
    p2p_passed: int = 0
    p2p_total: int = 0
    detail: str = ""


def parse_junit(path: Path) -> dict[str, bool]:
    if not path.is_file():
        return {}
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return {}
    results: dict[str, bool] = {}
    for case in tree.iter("testcase"):
        name = case.get("name", "")
        file_name = case.get("file")
        classname = case.get("classname", "")
        if file_name:
            file_name = file_name.replace("\\", "/").removeprefix("./")
        elif classname:
            file_name = classname.replace(".", "/") + ".py"
        node = f"{file_name}::{name}" if file_name else name
        failed = case.find("failure") is not None or case.find("error") is not None
        results[node] = not failed
    return results


def _lookup(results: dict[str, bool], node: str) -> bool:
    if node in results:
        return results[node]
    for key, passed in results.items():
        if key.endswith(node) or node.endswith(key):
            return passed
    return False


def _apply_patch_in_container(
    sandbox: DockerSandbox,
    task: Task,
    workspace: Path,
    patch_text: str,
    work_root: Path,
    *,
    name: str,
) -> tuple[bool, str]:
    patch_dir = work_root / "patches"
    patch_dir.mkdir(parents=True, exist_ok=True)
    patch_path = patch_dir / f"{name}.patch"
    patch_path.write_text(patch_text, encoding="utf-8", newline="\n")
    result = sandbox.run(
        image=task.image,
        workspace=workspace,
        command=[
            "python",
            "-B",
            "/opt/applier/entry.py",
            "--mode",
            "apply",
            "--workspace",
            "/workspace/repo",
            "--patch",
            f"/opt/patches/{patch_path.name}",
        ],
        network=False,
        timeout=60,
        extra_mounts=((_AGENT_DIR, "/opt/applier"), (patch_dir, "/opt/patches")),
    )
    if result.timed_out:
        return False, "patch apply timed out"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:500]
        return False, detail or f"patch apply failed with exit {result.returncode}"
    return True, ""


def _run_tests(
    sandbox: DockerSandbox,
    task: Task,
    workspace: Path,
    nodes: tuple[str, ...],
    *,
    timeout: int,
):
    (workspace / ".harness").mkdir(parents=True, exist_ok=True)
    command = f"{task.setup.test_cmd} --junitxml=.harness/junit.xml"
    if nodes:
        command += " " + shlex.join(nodes)
    return sandbox.run(
        image=task.image,
        workspace=workspace,
        command=["sh", "-lc", command],
        network=False,
        timeout=timeout,
    )


def _count_results(
    sandbox: DockerSandbox,
    task: Task,
    workspace: Path,
    nodes: tuple[str, ...],
    *,
    timeout: int,
) -> tuple[int, int, str]:
    result = _run_tests(sandbox, task, workspace, nodes, timeout=timeout)
    if result.timed_out:
        return 0, len(nodes) or 1, "test command timed out"
    parsed = parse_junit(workspace / ".harness" / "junit.xml")
    if not parsed:
        if result.returncode == 0:
            return len(nodes) or 1, len(nodes) or 1, "passed (exit code)"
        return 0, len(nodes) or 1, f"failed (exit {result.returncode})"
    if nodes:
        passed = sum(1 for node in nodes if _lookup(parsed, node))
        return passed, len(nodes), f"{passed}/{len(nodes)}"
    total = len(parsed)
    passed = sum(1 for value in parsed.values() if value)
    return passed, total, f"{passed}/{total}"


def grade_task(
    task: Task,
    sandbox: DockerSandbox,
    agent_patch: str,
    answer: str,
    work_root: Path,
) -> GradeResult:
    check = validate_patch(
        agent_patch,
        task.grading.allowed_paths,
        task.grading.forbidden_paths,
        allow_empty=True,
    )
    if not check.ok:
        outcome = Outcome.TAMPERED if check.tampered else Outcome.PATCH_INVALID
        return GradeResult(outcome, False, detail=check.reason)

    if task.grading.mode == "answers":
        if agent_patch.strip():
            return GradeResult(Outcome.TAMPERED, False, detail="answers mode forbids code changes")
        matched = answer_matches(answer, task.grading.expected_answers)
        outcome = Outcome.RESOLVED if matched else Outcome.FAILED_TESTS
        return GradeResult(outcome, matched, detail=f"answer matched={matched}")

    if task.grading.mode == "tests":
        return _grade_tests(task, sandbox, agent_patch, work_root)
    if task.grading.mode == "mutation":
        return _grade_mutation(task, sandbox, agent_patch, work_root)
    return GradeResult(Outcome.INFRA_ERROR, False, detail=f"unknown mode {task.grading.mode}")


def _grade_tests(
    task: Task,
    sandbox: DockerSandbox,
    agent_patch: str,
    work_root: Path,
) -> GradeResult:
    workspace = copy_repo(task, work_root / "grade-tests")
    if agent_patch.strip():
        ok, error = _apply_patch_in_container(
            sandbox, task, workspace, agent_patch, work_root, name="agent"
        )
        if not ok:
            return GradeResult(Outcome.PATCH_INVALID, False, detail=f"agent patch failed: {error}")

    if task.grading.test_patch is None:
        return GradeResult(Outcome.INFRA_ERROR, False, detail="tests mode requires test_patch")
    ok, error = _apply_patch_in_container(
        sandbox,
        task,
        workspace,
        task.grading.test_patch.read_text(encoding="utf-8"),
        work_root,
        name="test",
    )
    if not ok:
        return GradeResult(Outcome.INFRA_ERROR, False, detail=f"test patch failed: {error}")

    timeout = min(600, task.budget.wall_seconds)
    f2p_total = len(task.grading.fail_to_pass)
    f2p_passed, _, f2p_detail = _count_results(
        sandbox,
        task,
        workspace,
        task.grading.fail_to_pass,
        timeout=timeout,
    )

    if isinstance(task.grading.pass_to_pass, str):
        p2p_nodes: tuple[str, ...] = ()
    else:
        p2p_nodes = task.grading.pass_to_pass
    p2p_passed, p2p_total, p2p_detail = _count_results(
        sandbox,
        task,
        workspace,
        p2p_nodes,
        timeout=timeout,
    )

    resolved = (
        f2p_total > 0
        and f2p_passed == f2p_total
        and p2p_total > 0
        and p2p_passed == p2p_total
    )
    detail = f"f2p {f2p_detail}; p2p {p2p_detail}"
    return GradeResult(
        Outcome.RESOLVED if resolved else Outcome.FAILED_TESTS,
        resolved,
        f2p_passed,
        f2p_total,
        p2p_passed,
        p2p_total,
        detail,
    )


def _grade_mutation(
    task: Task,
    sandbox: DockerSandbox,
    agent_patch: str,
    work_root: Path,
) -> GradeResult:
    workspace = copy_repo(task, work_root / "grade-mutation")
    if agent_patch.strip():
        ok, error = _apply_patch_in_container(
            sandbox, task, workspace, agent_patch, work_root, name="agent"
        )
        if not ok:
            return GradeResult(Outcome.PATCH_INVALID, False, detail=f"agent patch failed: {error}")

    timeout = min(300, task.budget.wall_seconds)

    if isinstance(task.grading.pass_to_pass, str):
        p2p_nodes: tuple[str, ...] = ()
    else:
        p2p_nodes = task.grading.pass_to_pass
    p2p_passed, p2p_total, p2p_detail = _count_results(
        sandbox, task, workspace, p2p_nodes, timeout=timeout
    )
    if p2p_total == 0 or p2p_passed != p2p_total:
        return GradeResult(
            Outcome.FAILED_TESTS,
            False,
            0,
            len(task.grading.mutants),
            p2p_passed,
            p2p_total,
            f"p2p failed: {p2p_detail}",
        )

    killed = 0
    for index, mutant in enumerate(task.grading.mutants):
        mutant_workspace = work_root / f"mutant-{index}"
        if mutant_workspace.exists():
            safe_rmtree(mutant_workspace)
        shutil.copytree(workspace, mutant_workspace)
        init_git(mutant_workspace)
        ok, error = _apply_patch_in_container(
            sandbox,
            task,
            mutant_workspace,
            mutant.read_text(encoding="utf-8"),
            work_root,
            name=f"mutant-{index}",
        )
        if not ok:
            return GradeResult(
                Outcome.INFRA_ERROR,
                False,
                0,
                len(task.grading.mutants),
                p2p_passed,
                p2p_total,
                f"mutant {mutant.name} failed to apply: {error}",
            )
        result = _run_tests(sandbox, task, mutant_workspace, (), timeout=timeout)
        if result.timed_out:
            return GradeResult(
                Outcome.INFRA_ERROR,
                False,
                0,
                len(task.grading.mutants),
                p2p_passed,
                p2p_total,
                f"mutant {mutant.name} timed out",
            )
        if result.returncode != 0:
            killed += 1

    total = len(task.grading.mutants)
    threshold = task.grading.mutation_threshold or 0.0
    score = killed / total if total else 0.0
    resolved = total > 0 and score >= threshold
    return GradeResult(
        Outcome.RESOLVED if resolved else Outcome.FAILED_TESTS,
        resolved,
        killed,
        total,
        p2p_passed,
        p2p_total,
        f"mutation score {killed}/{total} ({score:.2f}), threshold {threshold:.2f}",
    )