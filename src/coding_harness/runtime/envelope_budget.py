"""Token counting, truncation, and item construction for envelopes."""

from __future__ import annotations

import math
from contextvars import ContextVar
from hashlib import sha256

from .tokenizer import Tokenizer

_ACTIVE_TOKENIZER: ContextVar[Tokenizer | None] = ContextVar(
    "envelope_tokenizer", default=None
)


def count_tokens(text: str) -> int:
    if not text:
        return 0
    tokenizer = _ACTIVE_TOKENIZER.get()
    if tokenizer is not None:
        return tokenizer.count_tokens(text)
    return max(1, math.ceil(len(text) / 4))


def sha256_text(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def truncate(text: str, limit_chars: int, reason: str = "budget"):
    if len(text) <= limit_chars:
        return text, None
    shown = text[:limit_chars]
    marker = f"[TRUNCATED: showing {limit_chars} of {len(text)} characters.]"
    hint = "Use read_file with offset or grep to narrow the result."
    return shown, {
        "reason": reason,
        "original_tokens": count_tokens(text),
        "shown_tokens": count_tokens(shown),
        "original_bytes": len(text.encode("utf-8")),
        "shown_bytes": len(shown.encode("utf-8")),
        "marker": marker,
        "hint": hint,
    }


def make_item(
    item_id: str,
    trust: str,
    source: str,
    content: str,
    truncated: dict | None = None,
    meta: dict | None = None,
) -> dict:
    tokens = count_tokens(content)
    if truncated:
        tokens += count_tokens(truncated["marker"])
        if truncated.get("hint"):
            tokens += count_tokens(truncated["hint"])
    return {
        "id": item_id,
        "trust": trust,
        "source": source,
        "content": content,
        "blob": None,
        "tokens": tokens,
        "sha": sha256_text(content),
        "truncated": truncated,
        "meta": meta or {},
    }