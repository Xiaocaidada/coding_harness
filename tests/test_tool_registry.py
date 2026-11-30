from pathlib import Path

import pytest

from coding_harness.runtime.policy import Decision, PolicyEngine
from coding_harness.runtime.tool_registry import (
    DuplicateToolError,
    ToolContext,
    ToolRegistry,
    ToolRegistryError,
    ToolResult,
    ToolSpec,
    load_entrypoint_plugins,
    load_path_plugins,
    load_plugins,
    register_plugin_object,
)
from coding_harness.runtime.tools import (
    TOOL_SCHEMAS,
    BaselineTools,
    build_default_registry,
)


class FakeSandbox:
    pass


def _handler(context: ToolContext, args: dict) -> ToolResult:
    return ToolResult("echo", True, str(args.get("text", "")), 0, 1, "read")


def _spec(name: str = "echo", risk: str = "read") -> ToolSpec:
    return ToolSpec(
        name,
        "echo a value",
        {"type": "object", "properties": {"text": {"type": "string"}}},
        risk,
        _handler,
    )


class FakeEntryPoint:
    def __init__(self, name: str, obj=None, error: Exception | None = None) -> None:
        self.name = name
        self._obj = obj
        self._error = error

    def load(self):
        if self._error is not None:
            raise self._error
        return self._obj


def test_default_schemas_are_stable() -> None:
    registry = build_default_registry()

    assert TOOL_SCHEMAS == registry.schemas()
    assert [
        entry["function"]["name"] for entry in TOOL_SCHEMAS
    ] == [
        "read_file",
        "list_files",
        "grep",
        "apply_patch",
        "run_tests",
        "run_shell",
    ]
    assert registry.risk_map()["run_shell"] == "exec"
    assert registry.risk_map()["read_file"] == "read"


def test_duplicate_and_invalid_risk_are_rejected() -> None:
    registry = build_default_registry()

    with pytest.raises(DuplicateToolError):
        registry.register(_spec("read_file"))
    with pytest.raises(ToolRegistryError):
        registry.register(_spec("weird", risk="admin"))


def test_unknown_tool_and_handler_error_become_tool_results(
    tmp_path: Path,
) -> None:
    registry = ToolRegistry()
    context = ToolContext(tmp_path, FakeSandbox(), "c1")

    missing = registry.dispatch("missing", context, {})
    assert missing.ok is False
    assert "unknown tool" in missing.output

    def boom(context: ToolContext, args: dict) -> ToolResult:
        raise RuntimeError("boom")

    registry.register(ToolSpec("boom", "", {}, "read", boom))
    failed = registry.dispatch("boom", context, {})
    assert failed.ok is False
    assert "RuntimeError: boom" in failed.output


def test_register_plugin_object_accepts_single_and_list() -> None:
    registry = ToolRegistry()

    assert register_plugin_object(registry, _spec("one")) == ["one"]
    assert register_plugin_object(registry, [_spec("two"), _spec("three")]) == [
        "two",
        "three",
    ]
    assert registry.risk_map()["three"] == "read"


def test_entrypoint_plugin_failure_is_isolated() -> None:
    registry = ToolRegistry()
    good = FakeEntryPoint("good", _spec("echo"))
    bad = FakeEntryPoint("bad", error=RuntimeError("broken"))

    result = load_entrypoint_plugins(
        registry, entry_points=[good, bad], allowlist={"good", "bad"}
    )

    assert "echo" in result.loaded
    assert any("bad" in error for error in result.errors)
    assert registry.get("echo") is not None


def test_entrypoint_allowlist_skips_unlisted_plugins() -> None:
    registry = ToolRegistry()
    good = FakeEntryPoint("good", _spec("echo"))
    skipped = FakeEntryPoint("skipped", _spec("other"))

    result = load_entrypoint_plugins(
        registry, entry_points=[good, skipped], allowlist={"good"}
    )

    assert "echo" in result.loaded
    assert registry.get("other") is None


def test_plugin_cannot_override_builtin() -> None:
    registry = build_default_registry()
    original = registry.get("read_file")
    override = FakeEntryPoint("read_file", _spec("read_file"))

    result = load_entrypoint_plugins(
        registry, entry_points=[override], allowlist={"read_file"}
    )

    assert result.errors
    assert registry.get("read_file") is original


def test_path_plugin_loads_tools(tmp_path: Path) -> None:
    plugin = tmp_path / "plugin.py"
    plugin.write_text(
        "from coding_harness.runtime.tool_registry import ToolResult, ToolSpec\n"
        "\n"
        "def handler(context, args):\n"
        "    return ToolResult('echo', True, 'hi', 0, 0, 'read')\n"
        "\n"
        "TOOLS = [ToolSpec('echo', 'echo', "
        "{'type': 'object', 'properties': {}}, 'read', handler)]\n",
        encoding="utf-8",
    )
    registry = ToolRegistry()

    result = load_path_plugins(registry, [plugin])

    assert result.loaded == ("echo",)
    assert registry.get("echo") is not None


def test_load_plugins_reads_explicit_path_env(
    tmp_path: Path, monkeypatch
) -> None:
    plugin = tmp_path / "plugin.py"
    plugin.write_text(
        "from coding_harness.runtime.tool_registry import ToolResult, ToolSpec\n"
        "\n"
        "def handler(context, args):\n"
        "    return ToolResult('echo', True, 'hi', 0, 0, 'read')\n"
        "\n"
        "TOOLS = [ToolSpec('echo', 'echo', "
        "{'type': 'object', 'properties': {}}, 'read', handler)]\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("HARNESS_TOOL_PLUGINS", raising=False)
    monkeypatch.setenv("HARNESS_TOOL_PLUGIN_PATH", str(plugin))
    registry = ToolRegistry()

    result = load_plugins(registry)

    assert result.loaded == ("echo",)


def test_policy_uses_registry_risk_map() -> None:
    registry = ToolRegistry()
    registry.register(_spec("plugin_read", "read"))
    registry.register(_spec("plugin_exec", "exec"))
    registry.register(_spec("plugin_destructive", "destructive"))
    engine = PolicyEngine(
        allowed_paths=("**",),
        forbidden_paths=(),
        mode="ask",
        tool_risks=registry.risk_map(),
    )

    assert engine.decide("plugin_read", {}).decision is Decision.ALLOW
    assert engine.decide("plugin_exec", {}).decision is Decision.ASK
    assert engine.decide("plugin_destructive", {}).decision is Decision.DENY
    assert engine.decide("missing", {}).decision is Decision.DENY


def test_baseline_tools_exposes_plugin_schema_and_prompt(
    tmp_path: Path,
) -> None:
    registry = ToolRegistry()
    registry.register(_spec("echo"))
    tools = BaselineTools(
        tmp_path,
        FakeSandbox(),
        "c1",
        registry=registry,
        load_plugins_enabled=False,
    )

    result = tools.execute("echo", {"text": "hello"})

    assert result.ok is True
    assert result.output == "hello"
    assert tools.risk_map()["echo"] == "read"
    assert any(
        entry["function"]["name"] == "echo" for entry in tools.schemas()
    )
    assert "Additional registered tools:" in tools.prompt_text()
    assert "- echo " in tools.prompt_text()