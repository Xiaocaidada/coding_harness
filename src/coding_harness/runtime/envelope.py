"""Build a schema-valid ContextEnvelope for the baseline agent."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from .compaction import (
    HISTORY_KEEP_LAST,
    TOOL_KEEP_LAST,
    summarize_history,
    summarize_tool_results,
)
from .envelope_budget import (
    _ACTIVE_TOKENIZER,
    make_item,
    sha256_text,
    truncate,
)
from .envelope_sections import (
    ORDER,
    cache_prefix,
    expected_hit,
    make_section,
    render_messages,
)
from .prompts import (
    IDENTITY,
    OUTPUT_CONTRACT,
    POLICY,
    SYSTEM_PROMPT,
    TOOL_SPECS,
)
from .tokenizer import Tokenizer

SCHEMA_VERSION = "1.0"
BUILDER_VERSION = "baseline-0.1"
RENDERER_VERSION = "baseline-render-0.1"
TOKENIZER_ID = "heuristic:chars4"

__all__ = ["ORDER", "build_envelope"]


def envelope_id(envelope: dict) -> str:
    clone = json.loads(json.dumps(envelope, ensure_ascii=False))
    clone.pop("envelope_id", None)
    clone["accounting"]["actual_input"] = None
    clone["accounting"]["output"] = None
    clone["accounting"]["drift"] = None
    clone["cache"]["actual_hit_tokens"] = None
    canonical = json.dumps(clone, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_text(canonical)


def build_envelope(*, tokenizer: Tokenizer | None = None, **kwargs) -> tuple[dict, list[dict]]:
    token = _ACTIVE_TOKENIZER.set(tokenizer)
    try:
        return _build_envelope(**kwargs)
    finally:
        _ACTIVE_TOKENIZER.reset(token)


def _build_envelope(
    *,
    session_id: str,
    turn: int,
    step: int,
    issue: str,
    repo_map: str,
    history: list[dict],
    tool_results: list[dict],
    directive: str,
    parent: dict | None = None,
    window: int = 32_768,
    reserved_output: int = 4_096,
    scope: str = "agent:main",
    retrieved: list[dict] | None = None,
    compaction: bool = False,
    tool_specs: str | None = None,
    plan: str | None = None,
) -> tuple[dict, list[dict]]:
    safety_margin = max(256, window // 20)
    available = window - reserved_output - safety_margin

    repo_text, repo_trunc = truncate(repo_map, 6_000, "budget")
    history_keep = HISTORY_KEEP_LAST if compaction else 10
    tool_keep = TOOL_KEEP_LAST if compaction else 6
    history_entries = [
        (
            entry.get("role", "assistant"),
            entry.get("content", ""),
        )
        for entry in history[-history_keep:]
    ]
    tool_entries = list(tool_results[-tool_keep:])
    history_summary = (
        summarize_history(history, issue, keep_last=history_keep)
        if compaction
        else None
    )
    tool_summary = (
        summarize_tool_results(tool_results, keep_last=tool_keep)
        if compaction
        else None
    )
    warnings: list[str] = []
    if history_summary:
        warnings.append("compaction:history")
    if tool_summary:
        warnings.append("compaction:tool_results")

    while True:
        history_items = []
        if history_summary:
            history_items.append(
                make_item(
                    "h:summary",
                    "derived",
                    "compaction://history",
                    history_summary,
                )
            )
        for index, (role, content) in enumerate(history_entries):
            shown, truncated = truncate(content, 1_500, "budget")
            history_items.append(
                make_item(
                    f"h:{step}:{index}",
                    "agent" if role == "assistant" else "user",
                    f"history://{role}/{index}",
                    shown,
                    truncated,
                )
            )

        tool_items = []
        if tool_summary:
            tool_items.append(
                make_item(
                    "t:summary",
                    "derived",
                    "compaction://tool_results",
                    tool_summary,
                )
            )
        for index, entry in enumerate(tool_entries):
            shown, truncated = truncate(entry.get("content", ""), 1_500, "budget")
            tool_items.append(
                make_item(
                    f"t:{entry.get('call_id', index)}",
                    "untrusted",
                    f"tool://{entry.get('tool', 'tool')}/{entry.get('call_id', index)}",
                    shown,
                    truncated,
                    {"tool": entry.get("tool"), "ok": entry.get("ok", True)},
                )
            )

        retrieved_items = [
            make_item(
                str(item["id"]),
                str(item.get("trust", "untrusted")),
                str(item["source"]),
                str(item["content"]),
                meta=item.get("meta"),
            )
            for item in (retrieved or [])
        ]
        plan_items: list[dict] = []
        if plan:
            shown, truncated = truncate(plan, 1_500, "plan")
            plan_items.append(
                make_item(
                    "plan:planner",
                    "agent",
                    "plan://planner/v1",
                    shown,
                    truncated,
                    {"role": "planner"},
                )
            )

        sections = [
            make_section(
                "identity",
                [make_item("sys:identity", "system", "prompt://identity/v1", IDENTITY)],
            ),
            make_section(
                "policy",
                [make_item("sys:policy", "system", "prompt://policy/v1", POLICY)],
            ),
            make_section(
                "tool_specs",
                [make_item(
                    "sys:tools",
                    "system",
                    "prompt://tools/v1",
                    tool_specs or TOOL_SPECS,
                )],
            ),
            make_section(
                "output_contract",
                [
                    make_item(
                        "sys:output",
                        "system",
                        "prompt://output-contract/v1",
                        OUTPUT_CONTRACT,
                    )
                ],
            ),
            make_section(
                "environment",
                [
                    make_item(
                        "env:workspace",
                        "derived",
                        "env://workspace",
                        "cwd: /workspace/repo\n"
                        f"date: {datetime.now(UTC).strftime('%Y-%m-%d')}",
                    )
                ],
            ),
            make_section(
                "repo_map",
                [
                    make_item(
                        "map:repo",
                        "derived",
                        "index://workspace",
                        repo_text,
                        repo_trunc,
                    )
                ],
            ),
            make_section(
                "task",
                [make_item("user:task", "user", "user://turn1/task", issue)],
            ),
            make_section("retrieved", retrieved_items),
            make_section("memory", []),
            make_section("plan", plan_items),
            make_section("history", history_items),
            make_section("tool_results", tool_items),
            make_section(
                "turn_directive",
                [
                    make_item(
                        "sys:directive",
                        "system",
                        "runtime://directive",
                        directive,
                    )
                ],
            ),
        ]

        estimated = sum(section["rendered_tokens"] for section in sections)
        if estimated <= available:
            break
        if tool_entries:
            tool_entries.pop(0)
            continue
        if len(history_entries) > 1:
            history_entries.pop(0)
            continue
        if len(repo_text) > 1_500:
            repo_text = repo_text[:1_500]
            repo_trunc = None
            continue
        raise ValueError(
            f"context overflow: {estimated} tokens > {available} available"
        )

    prefix_sha, prefix_tokens = cache_prefix(sections)
    expected = expected_hit(parent, sections)

    envelope = {
        "schema_version": SCHEMA_VERSION,
        "envelope_id": "0" * 64,
        "session_id": session_id,
        "turn": turn,
        "step": step,
        "scope": scope,
        "parent_envelope_sha": parent["envelope_id"] if parent else None,
        "renderer_version": RENDERER_VERSION,
        "builder": {
            "builder_version": BUILDER_VERSION,
            "tokenizer_id": (
                active_tokenizer.tokenizer_id
                if (active_tokenizer := _ACTIVE_TOKENIZER.get()) is not None
                else TOKENIZER_ID
            ),
            "features": {
                "repo_map": True,
                "retrieval": bool(retrieved_items),
                "plan_section": False,
                "compaction": compaction,
                "history_summary": compaction,
            },
            "retrieval_top_k": len(retrieved_items),
            "history_keep_turns": 10,
            "tool_result_keep": 6,
        },
        "sections": sections,
        "budget": {
            "window": window,
            "reserved_output": reserved_output,
            "safety_margin": safety_margin,
            "available": available,
        },
        "cache": {
            "prefix_sha": prefix_sha,
            "prefix_tokens": prefix_tokens,
            "expected_hit_tokens": expected,
            "actual_hit_tokens": None,
        },
        "accounting": {
            "estimated_input": estimated,
            "actual_input": None,
            "output": None,
            "drift": None,
        },
        "warnings": warnings,
    }
    envelope["envelope_id"] = envelope_id(envelope)
    return envelope, render_messages(envelope)


def system_prompt() -> str:
    return SYSTEM_PROMPT