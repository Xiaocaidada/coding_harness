from coding_harness.runtime.policy import Decision, PolicyEngine

PATCH_SRC = """\
diff --git a/src/x.py b/src/x.py
--- a/src/x.py
+++ b/src/x.py
@@ -1 +1 @@
-a
+b
"""

PATCH_TESTS = PATCH_SRC.replace("src/x.py", "tests/test_x.py")
PATCH_DOCS = PATCH_SRC.replace("src/x.py", "docs/x.py")


def _engine(mode: str = "full_auto") -> PolicyEngine:
    return PolicyEngine(
        allowed_paths=("src/**",),
        forbidden_paths=("tests/**",),
        mode=mode,
    )


def test_read_tools_are_allowed() -> None:
    decision = _engine().decide("read_file", {"path": "src/x.py"})

    assert decision.decision is Decision.ALLOW
    assert decision.risk_tier == "read"


def test_patch_inside_allowed_paths_is_allowed() -> None:
    decision = _engine().decide("apply_patch", {"patch": PATCH_SRC})

    assert decision.decision is Decision.ALLOW
    assert decision.risk_tier == "write_workspace"


def test_patch_outside_allowed_paths_is_denied() -> None:
    decision = _engine().decide("apply_patch", {"patch": PATCH_DOCS})

    assert decision.decision is Decision.DENY
    assert decision.risk_tier == "write_outside"


def test_patch_touching_forbidden_paths_is_denied() -> None:
    engine = PolicyEngine(
        allowed_paths=("**",),
        forbidden_paths=("tests/**",),
    )

    decision = engine.decide("apply_patch", {"patch": PATCH_TESTS})

    assert decision.decision is Decision.DENY
    assert decision.risk_tier == "write_outside"


def test_run_tests_is_allowed() -> None:
    assert _engine().decide("run_tests", {}).decision is Decision.ALLOW


def test_read_only_shell_is_allowed() -> None:
    assert (
        _engine().decide("run_shell", {"command": "ls -la"}).decision
        is Decision.ALLOW
    )
    assert (
        _engine().decide("run_shell", {"command": "python -m pytest -q"}).decision
        is Decision.ALLOW
    )


def test_mutating_shell_asks() -> None:
    assert (
        _engine("ask").decide("run_shell", {"command": "mv a b"}).decision
        is Decision.ASK
    )


def test_full_auto_converts_ask_to_allow() -> None:
    assert (
        _engine("full_auto").decide("run_shell", {"command": "mv a b"}).decision
        is Decision.ALLOW
    )


def test_deny_mode_converts_ask_to_deny() -> None:
    assert (
        _engine("deny").decide("run_shell", {"command": "mv a b"}).decision
        is Decision.DENY
    )


def test_destructive_shell_is_denied_in_every_mode() -> None:
    for mode in ("full_auto", "ask", "deny"):
        decision = _engine(mode).decide("run_shell", {"command": "rm -rf /"})
        assert decision.decision is Decision.DENY
        assert decision.risk_tier == "destructive"


def test_unknown_tool_is_denied() -> None:
    decision = _engine().decide("write_everything", {})

    assert decision.decision is Decision.DENY
    assert decision.rule_id == "unknown_tool"