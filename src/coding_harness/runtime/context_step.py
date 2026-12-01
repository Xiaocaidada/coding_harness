"""Build one step's ContextEnvelope and rendered messages."""

from __future__ import annotations

from dataclasses import dataclass

from coding_harness.eval.models import Task

from .envelope import build_envelope
from .guard import NoProgressGuard
from .retrieval import RepoIndex
from .tokenizer import Tokenizer


@dataclass(frozen=True)
class StepContext:
    envelope: dict
    messages: list[dict]
    estimated_input: int
    expected_hit_tokens: int
    compactions: int
    retrieved_paths: tuple[str, ...]


def build_step_context(
    *,
    task: Task,
    session_id: str,
    step: int,
    step_limit: int,
    tokens_in: int,
    tokens_out: int,
    guard: NoProgressGuard,
    repo_index: RepoIndex,
    repo_map: str,
    history: list[dict],
    tool_results: list[dict],
    parent: dict | None,
    context_window: int,
    tokenizer: Tokenizer,
    tool_text: str,
    plan: str | None,
) -> StepContext:
    directive = (
        f"Step {step} of at most {step_limit}. "
        f"Token budget remaining: "
        f"{max(0, task.budget.max_tokens - tokens_in - tokens_out)}. "
        "Respond with exactly one JSON object."
        + guard.directive_suffix()
    )
    retrieval_query = task.issue + "\n" + "\n".join(
        str(entry.get("content", ""))[-1_000:]
        for entry in tool_results[-3:]
    )
    retrieved_items = repo_index.search(retrieval_query, top_k=12)
    envelope, messages = build_envelope(
        session_id=session_id,
        turn=1,
        step=step,
        issue=task.issue,
        repo_map=repo_map,
        history=history,
        tool_results=tool_results,
        directive=directive,
        parent=parent,
        window=context_window,
        tokenizer=tokenizer,
        retrieved=retrieved_items,
        compaction=True,
        tool_specs=tool_text,
        plan=plan,
    )
    retrieved_paths: list[str] = []
    for section in envelope["sections"]:
        if section["name"] != "retrieved":
            continue
        for item in section["items"]:
            path = item.get("meta", {}).get("path")
            if path:
                retrieved_paths.append(str(path))
    compactions = sum(
        1 for warning in envelope["warnings"] if "compact" in warning.lower()
    )
    return StepContext(
        envelope=envelope,
        messages=messages,
        estimated_input=envelope["accounting"]["estimated_input"],
        expected_hit_tokens=envelope["cache"]["expected_hit_tokens"],
        compactions=compactions,
        retrieved_paths=tuple(retrieved_paths),
    )