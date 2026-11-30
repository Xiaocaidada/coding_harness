"""Rule-based extractive compaction for history and tool results."""

from __future__ import annotations

HISTORY_KEEP_LAST = 5
TOOL_KEEP_LAST = 4
SUMMARY_CHARS = 1_200


def summarize_history(history: list[dict], issue: str, *, keep_last: int) -> str | None:
    if len(history) <= keep_last:
        return None
    older = history[:-keep_last]
    lines = ["[compacted history]", f"goal: {issue.strip()[:240]}"]
    lines.append(f"older_messages: {len(older)}")
    recent = [
        str(entry.get("content", "")).strip()[:240]
        for entry in older[-4:]
        if str(entry.get("content", "")).strip()
    ]
    if recent:
        lines.append("recent_older: " + " | ".join(recent))
    return "\n".join(lines)[:SUMMARY_CHARS]


def summarize_tool_results(
    tool_results: list[dict], *, keep_last: int
) -> str | None:
    if len(tool_results) <= keep_last:
        return None
    older = tool_results[:-keep_last]
    lines = ["[compacted tool results]", f"older_results: {len(older)}"]
    for entry in older[-6:]:
        content = str(entry.get("content", "")).strip().replace("\n", " ")[:180]
        lines.append(
            f"- {entry.get('tool', 'tool')} ok={entry.get('ok', True)}: {content}"
        )
    return "\n".join(lines)[:SUMMARY_CHARS]