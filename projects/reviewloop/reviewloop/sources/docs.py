"""Local documentation (README, docs/, ADRs) retrieved by relevance."""
from __future__ import annotations

from pathlib import Path

from ..context.retrieval import BM25
from .base import SourceDoc

DOC_EXT = {".md", ".mdx", ".rst", ".txt", ".adoc"}


def _iter_docs(root: Path, paths: list[str]):
    for p in paths:
        target = root / p
        if target.is_file() and target.suffix.lower() in DOC_EXT:
            yield target
        elif target.is_dir():
            for f in sorted(target.rglob("*")):
                if f.is_file() and f.suffix.lower() in DOC_EXT and f.stat().st_size < 300_000:
                    yield f


def _chunks(text: str, size: int = 2400) -> list[str]:
    parts, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) > size and cur:
            parts.append(cur)
            cur = ""
        cur += block + "\n\n"
    if cur.strip():
        parts.append(cur)
    return parts


def gather_docs(ws, query: str, k: int = 5) -> list[SourceDoc]:
    paths = ws.get("sources.docs.paths", ["README.md", "docs"])
    index = BM25()
    meta: dict[str, tuple[str, str, str]] = {}
    for repo in ws.repos():
        for f in _iter_docs(repo.path, paths):
            rel = f.relative_to(repo.path).as_posix()
            for i, chunk in enumerate(_chunks(f.read_text(encoding="utf-8", errors="replace"))):
                key = f"{repo.name}:{rel}#{i}"
                meta[key] = (repo.name, rel, chunk)
                index.add(key, f"{rel}\n{chunk}")
    out = []
    for doc, score in index.search(query, k=k):
        repo, rel, chunk = meta[doc.id]
        out.append(SourceDoc("doc", f"doc:{doc.id}", f"Dokumen {repo}/{rel}", chunk, rel, meta={"score": round(score, 2)}))
    return out
