from coding_harness.runtime.guard import NoProgressGuard


def test_allows_two_identical_calls_then_skips_third() -> None:
    guard = NoProgressGuard(max_identical=2)

    assert not guard.should_skip("read_file", {"path": "src/parser.py"})
    assert not guard.should_skip("read_file", {"path": "src/parser.py"})
    assert guard.should_skip("read_file", {"path": "src/parser.py"})
    assert not guard.should_skip("read_file", {"path": "src/lexer.py"})


def test_patch_resets_duplicate_counts() -> None:
    guard = NoProgressGuard(max_identical=1)
    assert not guard.should_skip("read_file", {"path": "a"})
    assert guard.should_skip("read_file", {"path": "a"})

    guard.note_patch()

    assert not guard.should_skip("read_file", {"path": "a"})


def test_full_suite_after_patch_sets_ready() -> None:
    guard = NoProgressGuard()
    guard.note_patch()
    guard.note_tests(0, full_suite=True)

    assert guard.ready_to_finish
    assert "final" in guard.directive_suffix()


def test_partial_suite_does_not_set_ready() -> None:
    guard = NoProgressGuard()
    guard.note_patch()
    guard.note_tests(0, full_suite=False)

    assert not guard.ready_to_finish
    assert guard.directive_suffix() == ""


def test_new_patch_clears_ready() -> None:
    guard = NoProgressGuard()
    guard.note_patch()
    guard.note_tests(0, full_suite=True)
    assert guard.ready_to_finish

    guard.note_patch()
    assert not guard.ready_to_finish


def test_guard_state_round_trips() -> None:
    guard = NoProgressGuard(max_identical=1)
    guard.should_skip("read_file", {"path": "a"})
    guard.note_patch()
    guard.note_tests(0, full_suite=True)

    restored = NoProgressGuard.from_dict(guard.to_dict())

    assert restored.ready_to_finish
    assert not restored.should_skip("read_file", {"path": "a"})
    assert restored.should_skip("read_file", {"path": "a"})