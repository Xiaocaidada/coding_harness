"""Paired statistics for two-arm ablations."""

from __future__ import annotations

import json
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from math import comb
from pathlib import Path

Pair = tuple[bool, bool]


@dataclass(frozen=True)
class McNemarResult:
    b: int
    c: int
    p_value: float


@dataclass(frozen=True)
class BootstrapResult:
    low: float
    high: float
    delta: float
    iterations: int
    seed: int


def mcnemar_exact(pairs: Iterable[Pair]) -> McNemarResult:
    """Two-sided exact McNemar test on paired binary outcomes.

    ``b`` counts A-only successes; ``c`` counts B-only successes.
    """
    b = 0
    c = 0
    for arm_a, arm_b in pairs:
        if arm_a and not arm_b:
            b += 1
        elif arm_b and not arm_a:
            c += 1
    discordant = b + c
    if discordant == 0:
        return McNemarResult(b=b, c=c, p_value=1.0)
    smaller = min(b, c)
    tail = sum(comb(discordant, index) for index in range(smaller + 1))
    p_value = min(1.0, 2.0 * tail / (2**discordant))
    return McNemarResult(b=b, c=c, p_value=p_value)


def _quantile(ordered: Sequence[float], fraction: float) -> float:
    if not ordered:
        return 0.0
    index = int(round(fraction * (len(ordered) - 1)))
    return ordered[max(0, min(len(ordered) - 1, index))]


def paired_bootstrap_ci(
    pairs: Iterable[Pair],
    *,
    iterations: int = 10_000,
    seed: int = 0,
    confidence: float = 0.95,
) -> BootstrapResult:
    """Percentile bootstrap CI for ``rate(B) - rate(A)`` with paired resampling."""
    items = list(pairs)
    if not items:
        return BootstrapResult(0.0, 0.0, 0.0, iterations, seed)
    if not 0.0 < confidence < 1.0:
        raise ValueError("confidence must be between 0 and 1")
    rng = random.Random(seed)
    size = len(items)
    deltas: list[float] = []
    for _ in range(iterations):
        arm_a = 0
        arm_b = 0
        for _ in range(size):
            value_a, value_b = items[rng.randrange(size)]
            arm_a += int(value_a)
            arm_b += int(value_b)
        deltas.append((arm_b - arm_a) / size)
    deltas.sort()
    alpha = (1.0 - confidence) / 2.0
    delta = (sum(int(b) for _, b in items) - sum(int(a) for a, _ in items)) / size
    return BootstrapResult(
        low=_quantile(deltas, alpha),
        high=_quantile(deltas, 1.0 - alpha),
        delta=delta,
        iterations=iterations,
        seed=seed,
    )


def _index(rows: Iterable[dict]) -> dict[tuple[str, int], bool]:
    indexed: dict[tuple[str, int], bool] = {}
    for row in rows:
        key = (str(row["task_id"]), int(row["repeat"]))
        if key in indexed:
            raise ValueError(f"duplicate result row: {key}")
        indexed[key] = bool(row["resolved"])
    return indexed


def paired_summary(
    rows_a: Iterable[dict],
    rows_b: Iterable[dict],
    *,
    iterations: int = 10_000,
    seed: int = 0,
) -> dict:
    """Pair rows by ``(task_id, repeat)`` and summarize A vs B."""
    index_a = _index(rows_a)
    index_b = _index(rows_b)
    keys_a = set(index_a)
    keys_b = set(index_b)
    if keys_a != keys_b:
        missing_b = sorted(keys_a - keys_b)
        missing_a = sorted(keys_b - keys_a)
        raise ValueError(
            f"unpaired rows: missing_in_b={missing_b} missing_in_a={missing_a}"
        )
    keys = sorted(index_a)
    pairs = [(index_a[key], index_b[key]) for key in keys]
    mcnemar = mcnemar_exact(pairs)
    bootstrap = paired_bootstrap_ci(
        pairs, iterations=iterations, seed=seed
    )
    resolved_a = sum(int(a) for a, _ in pairs)
    resolved_b = sum(int(b) for _, b in pairs)
    total = len(pairs)
    both = sum(1 for a, b in pairs if a and b)
    neither = sum(1 for a, b in pairs if not a and not b)
    return {
        "n": total,
        "a": {
            "resolved": resolved_a,
            "rate": resolved_a / total if total else 0.0,
        },
        "b": {
            "resolved": resolved_b,
            "rate": resolved_b / total if total else 0.0,
        },
        "delta": (resolved_b - resolved_a) / total if total else 0.0,
        "discordant": {
            "a_only": mcnemar.b,
            "b_only": mcnemar.c,
            "both": both,
            "neither": neither,
        },
        "mcnemar": {
            "b": mcnemar.b,
            "c": mcnemar.c,
            "p_value": mcnemar.p_value,
        },
        "bootstrap": {
            "low": bootstrap.low,
            "high": bootstrap.high,
            "iterations": bootstrap.iterations,
            "seed": bootstrap.seed,
        },
    }


def load_results(path: Path | str) -> list[dict]:
    rows: list[dict] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows