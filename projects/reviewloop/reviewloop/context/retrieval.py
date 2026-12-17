"""Lexical retrieval (BM25) with an optional embedding hook and graph-proximity boost."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

_WORD = re.compile(r"[A-Za-z][a-z0-9]+|[A-Z]+(?![a-z])|\d+|[^\W\d_]+", re.UNICODE)
STOP = {"the", "and", "for", "with", "this", "that", "from", "yang", "dan", "di", "ke", "dari", "untuk", "ini", "itu",
        "dengan", "atau", "pada", "akan", "is", "are", "to", "of", "in", "a", "an", "be", "it"}


def tokenize(text: str) -> list[str]:
    toks = []
    for w in _WORD.findall(text.replace("_", " ").replace("-", " ")):
        w = w.lower()
        if len(w) > 1 and w not in STOP:
            toks.append(w)
    return toks


@dataclass
class Doc:
    id: str
    text: str
    meta: dict = field(default_factory=dict)
    tokens: list[str] = field(default_factory=list)


class BM25:
    def __init__(self, k1: float = 1.4, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs: list[Doc] = []
        self.df: Counter = Counter()
        self.avgdl = 0.0

    def add(self, doc_id: str, text: str, meta: dict | None = None) -> None:
        d = Doc(doc_id, text, meta or {}, tokenize(text))
        self.docs.append(d)
        self.df.update(set(d.tokens))
        self.avgdl = sum(len(x.tokens) for x in self.docs) / len(self.docs)

    def search(self, query: str, k: int = 10, boost: Callable[[Doc], float] | None = None) -> list[tuple[Doc, float]]:
        q = tokenize(query)
        if not q or not self.docs:
            return []
        n = len(self.docs)
        scores = []
        for d in self.docs:
            tf = Counter(d.tokens)
            s = 0.0
            for t in set(q):
                if t not in tf:
                    continue
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                f = tf[t]
                s += idf * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * len(d.tokens) / (self.avgdl or 1)))
            if boost:
                s *= boost(d)
            if s > 0:
                scores.append((d, s))
        scores.sort(key=lambda x: -x[1])
        return scores[:k]


def hybrid_search(bm25: BM25, query: str, k: int = 10, embed: Callable[[str], list[float]] | None = None,
                  boost: Callable[[Doc], float] | None = None) -> list[tuple[Doc, float]]:
    """BM25 first; if an embedding function is supplied, re-rank the top 3k by cosine similarity (RRF fusion)."""
    lexical = bm25.search(query, k=k * 3, boost=boost)
    if not embed or not lexical:
        return lexical[:k]
    qv = embed(query)

    def cos(a, b):
        num = sum(x * y for x, y in zip(a, b))
        den = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1
        return num / den

    sem = sorted(lexical, key=lambda ds: -cos(qv, embed(ds[0].text[:2000])))
    rank = {}
    for i, (d, _) in enumerate(lexical):
        rank[d.id] = rank.get(d.id, 0) + 1 / (60 + i)
    for i, (d, _) in enumerate(sem):
        rank[d.id] = rank.get(d.id, 0) + 1 / (60 + i)
    by_id = {d.id: d for d, _ in lexical}
    return sorted(((by_id[i], s) for i, s in rank.items()), key=lambda x: -x[1])[:k]
