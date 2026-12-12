"""Rule-based buying signals (§4.7): expansion, hiring, tech adoption,
leadership change, ERP age. Each signal cites the chunk it came from, and its
strength decays with age (fresh news matters more)."""
from __future__ import annotations

from datetime import date

from ...account.crawl import split_sentences
from ..schemas import Signal
from . import extract
from .index import Chunk

RULES = [("expansion", "expansion"), ("hiring", "hiring"), ("leadership_change", "leadership"),
         ("tech_adoption", "tech_adoption")]


def _recency(published_at: str | None, today: date) -> float:
    if not published_at:
        return 0.5
    days = (today - date.fromisoformat(published_at[:10])).days
    return 0.9 if days <= 183 else 0.7 if days <= 365 else 0.5


def detect(chunks: list[Chunk], today: date) -> list[Signal]:
    out: list[Signal] = []
    seen: set[tuple[str, str]] = set()
    dated = [c for c in chunks if c.published_at]
    for kind, pattern in RULES:
        for c in dated:
            if (kind, c.url) in seen:
                continue
            for s in split_sentences(c.text):
                if not extract.PATTERNS[pattern].search(s):
                    continue
                if kind == "tech_adoption" and not (extract.tech_mentions([c]) or
                                                    any(w in s for w in ("portal", "SOC 2", "partner"))):
                    continue
                seen.add((kind, c.url))
                out.append(Signal(type=kind, summary=s, source_url=c.url, observed_at=c.published_at,
                                  strength=_recency(c.published_at, today), citation=c.id))
                break
    for name, age, c in extract.erp_age(chunks, today.year):
        if age >= 10:
            out.append(Signal(type="erp_age", summary=f"{name} has been in use for about {age} years.",
                              source_url=c.url, observed_at=c.published_at,
                              strength=round(min(0.95, 0.6 + (age - 10) / 30), 2), citation=c.id))
    return sorted(out, key=lambda s: (-s.strength, s.type, s.citation))
