"""Model pricing table and cost estimation.

Prices are intentionally explicit. Unknown cloud models return zero cost and
an ``unpriced`` version instead of inventing a number.
"""

from __future__ import annotations

from dataclasses import dataclass

PRICING_VERSION = "2026-11-30"


@dataclass(frozen=True)
class ModelPrice:
    """USD per one million tokens."""

    input_per_million: float
    output_per_million: float


# Fill entries only when the provider's price is confirmed.
PRICES: dict[str, ModelPrice] = {}


def estimate_cost(
    *,
    model: str,
    provider: str,
    input_tokens: int,
    output_tokens: int,
) -> tuple[float, str]:
    if provider in {"llamacpp", "local"}:
        return 0.0, "local-free"
    price = PRICES.get(model)
    if price is None:
        return 0.0, "unpriced"
    cost = (
        input_tokens * price.input_per_million
        + output_tokens * price.output_per_million
    ) / 1_000_000
    return cost, PRICING_VERSION