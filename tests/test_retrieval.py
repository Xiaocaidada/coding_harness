from pathlib import Path

from coding_harness.runtime.envelope import build_envelope
from coding_harness.runtime.retrieval import RepoIndex


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "parser.py").write_text(
        '''"""Parse quoted string literals."""


def parse_quoted(text):
    """Return a quoted literal."""
    return text
''',
        encoding="utf-8",
    )
    (root / "src" / "formatting.py").write_text(
        '''"""Format output."""


def wrap_text(value):
    return value
''',
        encoding="utf-8",
    )
    return root


def test_repo_map_contains_symbols(tmp_path: Path) -> None:
    index = RepoIndex(_repo(tmp_path))

    repo_map = index.repo_map()

    assert "src/parser.py" in repo_map
    assert "parse_quoted" in repo_map


def test_search_ranks_relevant_file_first(tmp_path: Path) -> None:
    index = RepoIndex(_repo(tmp_path))

    results = index.search("quoted string parser", top_k=2)

    assert results
    assert results[0]["meta"]["path"] == "src/parser.py"
    assert results[0]["trust"] == "untrusted"


def test_envelope_accepts_retrieved_items(tmp_path: Path) -> None:
    index = RepoIndex(_repo(tmp_path))
    retrieved = index.search("quoted string parser", top_k=1)

    envelope, _ = build_envelope(
        session_id="s_test",
        turn=1,
        step=1,
        issue="Fix quoted parsing.",
        repo_map=index.repo_map(),
        history=[],
        tool_results=[],
        directive="Step 1.",
        window=16_384,
        retrieved=retrieved,
    )

    section = next(
        item for item in envelope["sections"] if item["name"] == "retrieved"
    )
    assert section["items"]
    assert section["items"][0]["meta"]["path"] == "src/parser.py"
    assert envelope["builder"]["features"]["retrieval"] is True