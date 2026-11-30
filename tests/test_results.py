import json
from pathlib import Path

import pytest

from coding_harness.eval.runner import _verify_results_file


def _row(index: int) -> dict:
    return {"run_id": "run_test", "task_id": f"task-{index}"}


def _write_rows(path: Path, rows: list[dict]) -> None:
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def test_accepts_complete_results_file(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    _write_rows(path, [_row(1), _row(2), _row(3)])

    _verify_results_file(path, 3)


def test_rejects_nul_padding(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    path.write_bytes(b'{"run_id":"r","task_id":"t"}\n' + b"\x00" * 32)

    with pytest.raises(RuntimeError, match="NUL"):
        _verify_results_file(path, 1)


def test_rejects_wrong_row_count(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    _write_rows(path, [_row(1)])

    with pytest.raises(RuntimeError, match="expected 2 rows"):
        _verify_results_file(path, 2)


def test_rejects_malformed_json(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    path.write_text('{"run_id":"r","task_id":"t"}\nnot-json\n', encoding="utf-8")

    with pytest.raises(RuntimeError, match="not valid JSON"):
        _verify_results_file(path, 2)


def test_rejects_missing_identity_fields(tmp_path: Path) -> None:
    path = tmp_path / "results.jsonl"
    path.write_text('{"run_id":"r"}\n', encoding="utf-8")

    with pytest.raises(RuntimeError, match="not a result object"):
        _verify_results_file(path, 1)