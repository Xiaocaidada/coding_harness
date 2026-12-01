"""Tool registry, plugin loading, and the shared tool result type."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PLUGIN_GROUP = "coding_harness.tools"
VALID_RISK_TIERS = frozenset(
    {"read", "write_workspace", "exec", "destructive"}
)


class ToolRegistryError(ValueError):
    pass


class DuplicateToolError(ToolRegistryError):
    pass


@dataclass(frozen=True)
class ToolResult:
    name: str
    ok: bool
    output: str
    exit_code: int | None
    duration_ms: int
    risk_tier: str


@dataclass(frozen=True)
class ToolContext:
    workspace: Path
    sandbox: Any
    container_id: str
    session_id: str = ""


ToolHandler = Callable[[ToolContext, dict], ToolResult]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict
    risk_tier: str
    handler: ToolHandler

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass(frozen=True)
class PluginLoadResult:
    loaded: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not spec.name:
            raise ToolRegistryError("tool name must not be empty")
        if spec.risk_tier not in VALID_RISK_TIERS:
            raise ToolRegistryError(
                f"invalid risk tier for {spec.name}: {spec.risk_tier}"
            )
        if spec.name in self._specs:
            raise DuplicateToolError(f"tool already registered: {spec.name}")
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def schemas(self) -> list[dict]:
        return [spec.schema() for spec in self._specs.values()]

    def risk_map(self) -> dict[str, str]:
        return {name: spec.risk_tier for name, spec in self._specs.items()}

    def prompt_text(self, base: str, builtin_names: set[str]) -> str:
        extra = [
            spec
            for name, spec in self._specs.items()
            if name not in builtin_names
        ]
        if not extra:
            return base
        lines = [base, "", "Additional registered tools:"]
        for spec in extra:
            parameters = json.dumps(
                spec.parameters, ensure_ascii=False, sort_keys=True
            )
            lines.append(
                f"- {spec.name} {parameters}  # {spec.description}"
            )
        return "\n".join(lines)

    def dispatch(
        self, name: str, context: ToolContext, args: dict
    ) -> ToolResult:
        spec = self._specs.get(name)
        if spec is None:
            return ToolResult(
                name=name,
                ok=False,
                output=f"unknown tool: {name}",
                exit_code=None,
                duration_ms=0,
                risk_tier="read",
            )
        started = time.monotonic()
        try:
            result = spec.handler(context, args)
        except Exception as exc:  # noqa: BLE001 - tool errors are data
            return ToolResult(
                name=name,
                ok=False,
                output=f"{type(exc).__name__}: {exc}",
                exit_code=None,
                duration_ms=int((time.monotonic() - started) * 1000),
                risk_tier=spec.risk_tier,
            )
        if not isinstance(result, ToolResult):
            return ToolResult(
                name=name,
                ok=False,
                output=(
                    f"plugin tool {name} returned "
                    f"{type(result).__name__}, expected ToolResult"
                ),
                exit_code=None,
                duration_ms=int((time.monotonic() - started) * 1000),
                risk_tier=spec.risk_tier,
            )
        return result


def register_plugin_object(registry: ToolRegistry, obj: object) -> list[str]:
    if isinstance(obj, ToolSpec):
        registry.register(obj)
        return [obj.name]
    if isinstance(obj, (list, tuple, set)):
        names = []
        for item in obj:
            if not isinstance(item, ToolSpec):
                raise ToolRegistryError(
                    f"plugin items must be ToolSpec, got {type(item).__name__}"
                )
            registry.register(item)
            names.append(item.name)
        return names
    if callable(obj):
        result = obj(registry)
        if result is None:
            return []
        return register_plugin_object(registry, result)
    raise ToolRegistryError(
        f"plugin must be ToolSpec or iterable of ToolSpec, got {type(obj).__name__}"
    )


def load_entrypoint_plugins(
    registry: ToolRegistry,
    *,
    entry_points: Iterable[Any] | None = None,
    allowlist: set[str] | None = None,
) -> PluginLoadResult:
    candidates: list[Any]
    if entry_points is None:
        from importlib.metadata import entry_points as discover

        candidates = list(discover(group=PLUGIN_GROUP))
    else:
        candidates = list(entry_points)
    loaded: list[str] = []
    errors: list[str] = []
    for entry_point in candidates:
        name = str(getattr(entry_point, "name", ""))
        if allowlist is not None and name not in allowlist:
            continue
        try:
            names = register_plugin_object(registry, entry_point.load())
            loaded.extend(names or [name])
        except Exception as exc:  # noqa: BLE001 - isolate bad plugins
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return PluginLoadResult(tuple(loaded), tuple(errors))


def load_path_plugins(
    registry: ToolRegistry,
    paths: Iterable[str | Path],
) -> PluginLoadResult:
    loaded: list[str] = []
    errors: list[str] = []
    for raw_path in paths:
        path = Path(raw_path).resolve()
        module_name = f"_coding_harness_plugin_{abs(hash(str(path)))}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                raise ToolRegistryError(f"cannot load plugin module: {path}")
            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module
            spec.loader.exec_module(module)
            if hasattr(module, "TOOLS"):
                names = register_plugin_object(registry, module.TOOLS)
            elif hasattr(module, "register"):
                names = register_plugin_object(registry, module.register)
            else:
                raise ToolRegistryError(
                    f"plugin {path} must define TOOLS or register"
                )
            loaded.extend(names or [module_name])
        except Exception as exc:  # noqa: BLE001 - isolate bad plugins
            errors.append(f"{path}: {type(exc).__name__}: {exc}")
    return PluginLoadResult(tuple(loaded), tuple(errors))


def load_plugins(registry: ToolRegistry) -> PluginLoadResult:
    """Load only operator-selected plugins.

    ``HARNESS_TOOL_PLUGINS`` is a comma-separated entry-point allowlist.
    ``HARNESS_TOOL_PLUGIN_PATH`` is an explicit path fallback, separated by
    ``os.pathsep``. Plugin code is trusted operator code, never model output.
    """
    allowlist_raw = os.environ.get("HARNESS_TOOL_PLUGINS", "").strip()
    paths_raw = os.environ.get("HARNESS_TOOL_PLUGIN_PATH", "").strip()
    result = PluginLoadResult()
    if allowlist_raw:
        allowlist = {
            name.strip() for name in allowlist_raw.split(",") if name.strip()
        }
        result = _merge(
            result,
            load_entrypoint_plugins(registry, allowlist=allowlist),
        )
    if paths_raw:
        result = _merge(
            result,
            load_path_plugins(registry, paths_raw.split(os.pathsep)),
        )
    return result


def _merge(left: PluginLoadResult, right: PluginLoadResult) -> PluginLoadResult:
    return PluginLoadResult(
        loaded=left.loaded + right.loaded,
        errors=left.errors + right.errors,
    )