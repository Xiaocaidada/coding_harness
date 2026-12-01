"""Load resumable session state or create a fresh one."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from .guard import NoProgressGuard
from .retrieval import RepoIndex
from .state import CheckpointStore, LoadedCheckpoint


@dataclass(frozen=True)
class ResumeData:
    session_id: str
    history: list[dict]
    tool_results: list[dict]
    parent: dict | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    pricing_version: str
    guard: NoProgressGuard
    applied_patches: set[str]
    repo_map: str
    previous_container: str | None
    base_wall_ms: int
    start_step: int
    loaded: LoadedCheckpoint | None
    resumed: bool


def load_session(
    *,
    store: CheckpointStore,
    repo_index: RepoIndex,
    resume: bool,
    session_id_hint: str | None,
) -> ResumeData:
    loaded = store.load_latest() if resume else None
    if loaded is not None:
        state = loaded.state
        if state.status == "completed":
            store.close()
            raise RuntimeError(
                f"session {state.session_id} is already completed"
            )
        session_id = state.session_id
        return ResumeData(
            session_id=session_id,
            history=list(state.history),
            tool_results=list(state.tool_results),
            parent=state.parent_envelope,
            tokens_in=state.tokens_in,
            tokens_out=state.tokens_out,
            cost_usd=state.cost_usd,
            pricing_version=state.pricing_version,
            guard=NoProgressGuard.from_dict(state.guard_state),
            applied_patches=set(state.applied_patches)
            | store.applied_patches(session_id),
            repo_map=repo_index.repo_map(),
            previous_container=state.container_id,
            base_wall_ms=state.wall_ms,
            start_step=state.step + 1,
            loaded=loaded,
            resumed=True,
        )
    session_id = session_id_hint or (
        "s_"
        + datetime.now(UTC).strftime("%Y%m%d_%H%M%S_")
        + secrets.token_hex(2)
    )
    return ResumeData(
        session_id=session_id,
        history=[],
        tool_results=[],
        parent=None,
        tokens_in=0,
        tokens_out=0,
        cost_usd=0.0,
        pricing_version="unpriced",
        guard=NoProgressGuard(),
        applied_patches=set(),
        repo_map=repo_index.repo_map(),
        previous_container=None,
        base_wall_ms=0,
        start_step=1,
        loaded=None,
        resumed=False,
    )