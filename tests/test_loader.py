from pathlib import Path

from coding_harness.eval.loader import discover_tasks, load_task

TASKS_ROOT = Path(__file__).resolve().parents[1] / "docs" / "fixtures" / "tasks"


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


def test_discover_tasks() -> None:
    tasks = discover_tasks(TASKS_ROOT)

    assert [task.id for task in tasks] == [
        "py-bugfix-0007",
        "py-bugfix-cross-0001",
        "py-bugfix-local-0001",
        "py-bugfix-local-0002",
        "py-bugfix-local-0003",
        "py-debug-0001",
        "py-debug-0002",
        "py-env-0001",
        "py-feature-0001",
        "py-feature-0002",
        "py-qa-0001",
        "py-test-0001",
    ]
    categories = {task.category for task in tasks}
    assert "bugfix-localized" in categories
    assert "feature-add" in categories
    assert "multi-step-debug" in categories