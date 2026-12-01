from pathlib import Path

from coding_harness.eval.loader import discover_tasks, load_task, select_split

TASKS_ROOT = Path(__file__).resolve().parents[1] / "tasks"


def test_load_sample_task() -> None:
    task = load_task(TASKS_ROOT / "py-bugfix-0007")

    assert task.id == "py-bugfix-0007"
    assert task.version == 1
    assert task.grading.mode == "tests"
    assert task.grading.test_patch is not None
    assert task.grading.test_patch.is_file()
    assert task.grading.fail_to_pass == (
        "tests/test_parser.py::test_nested_quotes",
        "tests/test_parser.py::test_nested_quotes_single_outer",
    )
    assert task.grading.pass_to_pass == (
        "tests/test_parser.py::test_existing",
        "tests/test_parser.py::test_escaped_quote_still_works",
        "tests/test_lexer.py::test_tokenize_string",
    )
    assert task.local_repo is not None
    assert task.local_repo.is_dir()


def test_eval_image_override(monkeypatch) -> None:
    monkeypatch.setenv("HARNESS_EVAL_IMAGE", "ci-eval:test")

    task = load_task(TASKS_ROOT / "py-bugfix-0007")

    assert task.image == "ci-eval:test"


def test_discover_tasks() -> None:
    tasks = discover_tasks(TASKS_ROOT)

    assert len(tasks) == 30
    assert len({task.id for task in tasks}) == 30
    categories = {task.category for task in tasks}
    assert "bugfix-localized" in categories
    assert "bugfix-crossfile" in categories
    assert "feature-add" in categories
    assert "multi-step-debug" in categories


def test_split_filtering() -> None:
    tasks = discover_tasks(TASKS_ROOT)

    dev = select_split(tasks, "dev")
    holdout = select_split(tasks, "holdout")

    assert len(dev) == 20
    assert len(holdout) == 10
    assert all(not task.holdout for task in dev)
    assert all(task.holdout for task in holdout)
    assert len(select_split(tasks, "all")) == 30