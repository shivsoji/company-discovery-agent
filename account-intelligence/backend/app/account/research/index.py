"""Chunking + local hybrid retrieval (stands in for OpenSearch in the sandbox).

  chunk   one paragraph (or a short run of sentences) per chunk, id w<page>.<n>
  search  BM25 (lexical) + hashed bag-of-words cosine (a dependency-free stand-in
          for dense vectors) fused with Reciprocal Rank Fusion, k=60
Production swaps this class for OpenSearch hybrid search; the interface is the same.
"""
from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass

from ..crawl import Page, split_sentences

STOP = set("""a an the and or of to in on for by with at from as is are was were be been it its this that
these those has have had will would can could their our we us you your he she they them his her than
into over about also which who what when where how all any more most other some such per""".split())
_TOKEN = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")
MAX_CHUNK_SENTENCES = 4


def tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in STOP]


def stem(token: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(token) > len(suffix) + 3 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


def terms(text: str) -> list[str]:
    return [stem(t) for t in tokens(text)]


@dataclass(frozen=True)
class Chunk:
    id: str
    url: str
    title: str | None
    published_at: str | None
    text: str


def chunk_pages(pages: list[Page]) -> list[Chunk]:
    out = []
    for p_idx, page in enumerate(sorted(pages, key=lambda p: p.url), start=1):
        n = 0
        for para in page.text.split("\n\n"):
            if len(para.split()) <= 4 and not para.rstrip().endswith((".", "!", "?")):
                continue                                   # a heading, not content
            sentences = split_sentences(para)
            for i in range(0, len(sentences), MAX_CHUNK_SENTENCES):
                n += 1
                out.append(Chunk(id=f"w{p_idx}.{n}", url=page.url, title=page.title,
                                 published_at=page.published_at,
                                 text=" ".join(sentences[i:i + MAX_CHUNK_SENTENCES])))
    return out


class HybridIndex:
    DIM = 512

    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        self.docs = [terms(c.text + " " + (c.title or "")) for c in chunks]
        self.df = Counter(t for d in self.docs for t in set(d))
        self.avgdl = (sum(len(d) for d in self.docs) / len(self.docs)) if self.docs else 0.0
        self.vectors = [self._vec(d) for d in self.docs]

    def _vec(self, toks: list[str]) -> list[float]:
        v = [0.0] * self.DIM
        grams = toks + [a + "_" + b for a, b in zip(toks, toks[1:])]
        for g in grams:
            h = int(hashlib.md5(g.encode()).hexdigest(), 16)
            v[h % self.DIM] += 1.0 if (h >> 9) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def _bm25(self, q: list[str], k1: float = 1.5, b: float = 0.75) -> list[float]:
        n = len(self.docs)
        scores = []
        for d in self.docs:
            tf = Counter(d)
            s = 0.0
            for t in q:
                if t not in tf:
                    continue
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d) / (self.avgdl or 1)))
            scores.append(s)
        return scores

    def search(self, query: str, k: int = 6) -> list[tuple[Chunk, float]]:
        if not self.chunks:
            return []
        q = terms(query)
        bm = self._bm25(q)
        qv = self._vec(q)
        dense = [sum(a * b for a, b in zip(qv, v)) for v in self.vectors]
        fused: dict[int, float] = {}
        for scores in (bm, dense):
            ranked = sorted(range(len(scores)), key=lambda i: -scores[i])
            for rank, i in enumerate(ranked):
                if scores[i] > 0:
                    fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank + 1)
        best = sorted(fused, key=lambda i: (-fused[i], self.chunks[i].id))[:k]
        return [(self.chunks[i], round(fused[i], 5)) for i in best]
