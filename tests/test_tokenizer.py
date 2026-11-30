from coding_harness.runtime.envelope import build_envelope
from coding_harness.runtime.tokenizer import (
    CalibratedTokenizer,
    HeuristicTokenizer,
    tokenizer_for,
)


def test_heuristic_tokenizer_counts_chars4() -> None:
    tokenizer = HeuristicTokenizer()

    assert tokenizer.tokenizer_id == "heuristic:chars4"
    assert tokenizer.count_tokens("a" * 8) == 2
    assert tokenizer.count_tokens("") == 0


def test_calibrated_tokenizer_updates_factor() -> None:
    tokenizer = CalibratedTokenizer(HeuristicTokenizer())

    tokenizer.observe(estimated=100, actual=120)

    assert tokenizer.samples == 1
    assert tokenizer.factor > 1.0
    assert tokenizer.count_tokens("a" * 8) == 3
    assert tokenizer.tokenizer_id.startswith("calibrated:")


def test_tokenizer_for_falls_back_without_env(monkeypatch) -> None:
    monkeypatch.delenv("HARNESS_TOKENIZER_PATH", raising=False)

    tokenizer = tokenizer_for("model", "aliyun")

    assert isinstance(tokenizer, CalibratedTokenizer)


def test_envelope_records_tokenizer_id() -> None:
    tokenizer = HeuristicTokenizer()
    envelope, _ = build_envelope(
        session_id="s_test",
        turn=1,
        step=1,
        issue="Fix it.",
        repo_map="src/a.py (10 bytes)",
        history=[],
        tool_results=[],
        directive="Step 1.",
        window=8_192,
        tokenizer=tokenizer,
    )

    assert envelope["builder"]["tokenizer_id"] == "heuristic:chars4"
    assert envelope["sections"][0]["items"][0]["tokens"] > 0