"""Pluggable token counting with an exact-tokenizer and calibrated fallback."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class Tokenizer(Protocol):
    tokenizer_id: str

    def count_tokens(self, text: str) -> int: ...

    def observe(self, estimated: int, actual: int) -> None: ...


@dataclass
class HeuristicTokenizer:
    chars_per_token: float = 4.0
    tokenizer_id: str = "heuristic:chars4"

    def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        return max(1, math.ceil(len(text) / self.chars_per_token))

    def observe(self, estimated: int, actual: int) -> None:
        return None


@dataclass
class CalibratedTokenizer:
    base: Tokenizer
    factor: float = 1.0
    samples: int = 0

    @property
    def tokenizer_id(self) -> str:
        return f"calibrated:{self.base.tokenizer_id}"

    def count_tokens(self, text: str) -> int:
        base = self.base.count_tokens(text)
        if not base:
            return 0
        return max(1, math.ceil(base * self.factor))

    def observe(self, estimated: int, actual: int) -> None:
        if estimated <= 0 or actual <= 0:
            return
        ratio = min(2.0, max(0.5, actual / estimated))
        if self.samples == 0:
            self.factor = ratio
        else:
            # Exponential moving average: react to provider drift without jumping.
            self.factor = 0.7 * self.factor + 0.3 * ratio
        self.samples += 1


class QwenTokenizer:
    def __init__(self, path: Path) -> None:
        from tokenizers import Tokenizer as RawTokenizer  # type: ignore[import-not-found]

        self._tokenizer = RawTokenizer.from_file(str(path))
        self.tokenizer_id = f"qwen:{path.name}"

    def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        return len(self._tokenizer.encode(text, add_special_tokens=False).ids)

    def observe(self, estimated: int, actual: int) -> None:
        return None


def tokenizer_for(model: str, provider: str) -> Tokenizer:
    """Use an exact tokenizer when configured, otherwise calibrate the heuristic."""
    path = os.environ.get("HARNESS_TOKENIZER_PATH", "").strip()
    if path:
        candidate = Path(path)
        if candidate.is_file():
            try:
                return QwenTokenizer(candidate)
            except ImportError:
                pass
    return CalibratedTokenizer(HeuristicTokenizer())