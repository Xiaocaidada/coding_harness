"""AST symbol index and lexical BM25 retrieval for Python repositories."""

from __future__ import annotations

import ast
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {".git", ".harness", "__pycache__", ".pytest_cache", ".venv"}
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MAX_INDEX_CHARS = 50_000


@dataclass(frozen=True)
class _Document:
    path: str
    text: str
    summary: str
    tokens: tuple[str, ...]


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(match.lower() for match in TOKEN_RE.findall(text))


def _signature(node: ast.AST) -> str:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = [arg.arg for arg in node.args.args]
        return f"{node.name}({', '.join(args)})"
    if isinstance(node, ast.ClassDef):
        return f"class {node.name}"
    return ""


def _summarize(path: str, tree: ast.Module, source: str) -> str:
    symbols: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            signature = _signature(node)
            if signature:
                symbols.append(signature)
    docstring = ast.get_docstring(tree) or ""
    lines = [path]
    if docstring:
        lines.append(docstring[:300])
    if symbols:
        lines.append("symbols: " + ", ".join(symbols[:25]))
    interesting = [
        line.strip()
        for line in source.splitlines()
        if line.strip().startswith(("import ", "from "))
    ]
    if interesting:
        lines.append("imports: " + "; ".join(interesting[:12]))
    return "\n".join(lines)[:1_500]


class RepoIndex:
    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve()
        self.documents: list[_Document] = []
        self._doc_freq: Counter[str] = Counter()
        self._avg_len = 1.0
        self.refresh()

    def refresh(self) -> None:
        documents: list[_Document] = []
        for path in sorted(self.workspace.rglob("*.py")):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if not path.is_file():
                continue
            try:
                source = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            relative = path.relative_to(self.workspace).as_posix()
            try:
                tree = ast.parse(source)
            except SyntaxError:
                tree = ast.Module(body=[], type_ignores=[])
            summary = _summarize(relative, tree, source)
            documents.append(
                _Document(
                    path=relative,
                    text=source[:MAX_INDEX_CHARS],
                    summary=summary,
                    tokens=_tokens(summary + "\n" + source[:MAX_INDEX_CHARS]),
                )
            )
        self.documents = documents
        self._doc_freq = Counter()
        total = 0
        for document in documents:
            total += len(document.tokens)
            for token in set(document.tokens):
                self._doc_freq[token] += 1
        self._avg_len = total / len(documents) if documents else 1.0

    def repo_map(self, max_entries: int = 200) -> str:
        lines = []
        for document in self.documents[:max_entries]:
            first = document.summary.splitlines()
            symbols = next(
                (line for line in first if line.startswith("symbols: ")), ""
            )
            lines.append(
                f"{document.path} ({len(document.text)} chars)"
                + (f" {symbols}" if symbols else "")
            )
        if len(self.documents) > max_entries:
            lines.append("... truncated")
        return "\n".join(lines)

    def search(self, query: str, top_k: int = 12) -> list[dict]:
        query_tokens = _tokens(query)
        if not query_tokens or not self.documents:
            return []
        scores: list[tuple[float, _Document]] = []
        total_docs = len(self.documents)
        k1 = 1.5
        b = 0.75
        for document in self.documents:
            counts = Counter(document.tokens)
            length = len(document.tokens) or 1
            score = 0.0
            for token in set(query_tokens):
                frequency = counts.get(token, 0)
                if not frequency:
                    continue
                doc_freq = self._doc_freq.get(token, 0)
                idf = math.log(1 + (total_docs - doc_freq + 0.5) / (doc_freq + 0.5))
                score += idf * (
                    frequency * (k1 + 1)
                    / (
                        frequency
                        + k1 * (1 - b + b * length / self._avg_len)
                    )
                )
            if score > 0:
                scores.append((score, document))
        scores.sort(key=lambda item: item[0], reverse=True)
        return [
            {
                "id": f"ret:{document.path}",
                "trust": "untrusted",
                "source": f"retrieval://{document.path}",
                "content": document.summary,
                "meta": {"path": document.path, "score": round(score, 4)},
            }
            for score, document in scores[:top_k]
        ]