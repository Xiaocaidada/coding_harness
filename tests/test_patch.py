from coding_harness.eval.patch import (
    answer_matches,
    normalize_answer,
    parse_patch_paths,
    validate_patch,
)

SRC_PATCH = """\
diff --git a/src/parser.py b/src/parser.py
--- a/src/parser.py
+++ b/src/parser.py
@@ -1,3 +1,3 @@
-old line
+new line
 context
"""

TEST_PATCH = """\
diff --git a/tests/test_parser.py b/tests/test_parser.py
--- a/tests/test_parser.py
+++ b/tests/test_parser.py
@@ -1,2 +1,2 @@
-old
+new
 keep
"""


def test_parse_patch_paths() -> None:
    assert parse_patch_paths(SRC_PATCH) == ("src/parser.py",)
    assert parse_patch_paths("") == ()


def test_allowed_path_passes() -> None:
    check = validate_patch(SRC_PATCH, ("src/**",), ("tests/**",))

    assert check.ok
    assert check.changed_lines == 2
    assert not check.tampered


def test_forbidden_path_is_tampered() -> None:
    check = validate_patch(TEST_PATCH, ("src/**",), ("tests/**",))

    assert not check.ok
    assert check.tampered
    assert "forbidden" in check.reason


def test_outside_allowed_set_is_tampered() -> None:
    check = validate_patch(SRC_PATCH, ("docs/**",), ())

    assert not check.ok
    assert check.tampered


def test_binary_patch_rejected() -> None:
    check = validate_patch("diff --git a/x b/x\nBinary files a/x and b/x differ\n", ("**",), ())

    assert not check.ok
    assert not check.tampered


def test_empty_patch_policy() -> None:
    assert not validate_patch("", ("src/**",), ()).ok
    assert validate_patch("", ("src/**",), (), allow_empty=True).ok


def test_answer_normalization_and_match() -> None:
    assert normalize_answer("  Src/Parser.py:_scan_string.  ") == "src/parser.py:_scan_string"
    assert answer_matches("src/parser.py:_scan_string", ("src/parser.py:_scan_string",))
    assert not answer_matches("src/lexer.py:tokenize", ("src/parser.py:_scan_string",))