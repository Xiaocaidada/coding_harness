"""No-progress detection for the baseline agent loop."""

from __future__ import annotations

import json

MAX_IDENTICAL_CALLS = 2


class NoProgressGuard:
    """Blocks repeated identical calls and nudges the model to finish.

    - The first `max_identical` calls with the same name+args are allowed.
    - Later identical calls are skipped with a corrective tool result.
    - Applying a patch clears call counts (re-reading after an edit is valid).
    - A full test suite passing after a patch sets `ready_to_finish`.
    """

    def __init__(self, max_identical: int = MAX_IDENTICAL_CALLS) -> None:
        self.max_identical = max_identical
        self._counts: dict[str, int] = {}
        self._patch_applied = False
        self._tests_passed_after_patch = False

    @staticmethod
    def signature(name: str, args: dict) -> str:
        encoded = json.dumps(
            args, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return f"{name}:{encoded}"

    def should_skip(self, name: str, args: dict) -> bool:
        key = self.signature(name, args)
        count = self._counts.get(key, 0)
        self._counts[key] = count + 1
        return count >= self.max_identical

    def note_patch(self) -> None:
        self._patch_applied = True
        self._tests_passed_after_patch = False
        self._counts.clear()

    def note_tests(self, exit_code: int | None, *, full_suite: bool) -> None:
        if full_suite and self._patch_applied and exit_code == 0:
            self._tests_passed_after_patch = True

    @property
    def ready_to_finish(self) -> bool:
        return self._tests_passed_after_patch

    def to_dict(self) -> dict:
        return {
            "max_identical": self.max_identical,
            "counts": dict(self._counts),
            "patch_applied": self._patch_applied,
            "tests_passed_after_patch": self._tests_passed_after_patch,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "NoProgressGuard":
        guard = cls(max_identical=int(data.get("max_identical", MAX_IDENTICAL_CALLS)))
        guard._counts = dict(data.get("counts", {}))
        guard._patch_applied = bool(data.get("patch_applied", False))
        guard._tests_passed_after_patch = bool(
            data.get("tests_passed_after_patch", False)
        )
        return guard

    def directive_suffix(self) -> str:
        if self.ready_to_finish:
            return (
                " The patch is applied and the full test suite passes. "
                'Do not keep reading; return {"final": "..."} now.'
            )
        return ""