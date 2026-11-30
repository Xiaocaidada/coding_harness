"""Context-quality metric formulas."""

from __future__ import annotations


def token_drift(estimated: int, actual: int) -> float | None:
    if actual <= 0:
        return None
    return (estimated - actual) / actual


def cache_hit_ratio(cached_tokens: int, expected_hit_tokens: int) -> float | None:
    if expected_hit_tokens <= 0:
        return None
    # Providers may cache more than the envelope's longest-prefix estimate.
    # A hit rate above 100% is not meaningful, so cap it.
    return min(1.0, cached_tokens / expected_hit_tokens)


def truncation_rate(truncated_results: int, tool_results: int) -> float | None:
    if tool_results <= 0:
        return None
    return truncated_results / tool_results


def retrieval_hit_rate(retrieval_hits: int, retrieved_files: int) -> float | None:
    if retrieved_files <= 0:
        return None
    return retrieval_hits / retrieved_files