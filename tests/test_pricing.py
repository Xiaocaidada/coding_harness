from coding_harness.runtime import pricing
from coding_harness.runtime.pricing import ModelPrice, estimate_cost


def test_local_provider_is_free() -> None:
    cost, version = estimate_cost(
        model="/models/qwen.gguf",
        provider="llamacpp",
        input_tokens=1_000,
        output_tokens=500,
    )

    assert cost == 0.0
    assert version == "local-free"


def test_unknown_cloud_model_is_unpriced() -> None:
    cost, version = estimate_cost(
        model="unknown-cloud-model",
        provider="aliyun",
        input_tokens=1_000,
        output_tokens=500,
    )

    assert cost == 0.0
    assert version == "unpriced"


def test_known_price_is_applied(monkeypatch) -> None:
    monkeypatch.setitem(pricing.PRICES, "priced-model", ModelPrice(1.0, 2.0))

    cost, version = estimate_cost(
        model="priced-model",
        provider="aliyun",
        input_tokens=1_000_000,
        output_tokens=500_000,
    )

    assert cost == 2.0
    assert version == pricing.PRICING_VERSION