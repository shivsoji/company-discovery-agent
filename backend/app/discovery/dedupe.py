"""Entity resolution (§3.6 week 3, §3.1 MUST / MUST NOT).

Order of rules, first match wins:

  1. both have a domain:  same domain -> MERGE; different domains -> DISTINCT
     (we never merge on name alone when domains differ)
  2. different countries  -> DISTINCT
  3. same normalised name -> MERGE
  4. trigram similarity >= merge_at (0.92)      -> MERGE
  5. trigram similarity >= review_from (0.75)   -> REVIEW (queue, never auto-merged)
  6. otherwise            -> DISTINCT

Trigram similarity is the pg_trgm definition, so the Postgres port can use
similarity() with identical results.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal, Protocol

from .normalise import name_key

Decision = Literal["merge", "review", "distinct"]


class Entity(Protocol):
    @property
    def key(self) -> str: ...
    @property
    def domain(self) -> str | None: ...
    @property
    def country(self) -> str: ...


def trigrams(text: str) -> set[str]:
    grams: set[str] = set()
    for word in text.split():
        padded = f"  {word} "
        grams.update(padded[i : i + 3] for i in range(len(padded) - 2))
    return grams


def similarity(a: str, b: str) -> float:
    ta, tb = trigrams(a), trigrams(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def decide(a: Entity, b: Entity, merge_at: float, review_from: float) -> tuple[Decision, float, str]:
    if a.domain and b.domain:
        if a.domain == b.domain:
            return "merge", 1.0, "same domain"
        return "distinct", 0.0, "domains differ"
    if a.country != b.country:
        return "distinct", 0.0, "countries differ"
    if a.key and a.key == b.key:
        return "merge", 1.0, "same normalised name and country"
    sim = similarity(a.key, b.key)
    if sim >= merge_at:
        return "merge", sim, f"name similarity {sim:.2f}"
    if sim >= review_from:
        return "review", sim, f"name similarity {sim:.2f} needs a person"
    return "distinct", sim, "names differ"


@dataclass
class Simple:
    """A bare entity, used by the golden-set evaluation and tests."""
    name: str
    domain: str | None
    country: str

    @property
    def key(self) -> str:
        return name_key(self.name)


def _blocks(entity: Entity) -> list[str]:
    """Candidate blocking: domain, and country + first three letters of the key."""
    out = []
    if entity.domain:
        out.append(f"d:{entity.domain}")
    if entity.key:
        out.append(f"n:{entity.country}:{entity.key[:3]}")
    return out


def cluster(
    entities: list[Entity], merge_at: float, review_from: float
) -> tuple[list[list[int]], list[tuple[int, int, float, str]]]:
    """Groups entities that are the same company.

    Returns (clusters as index lists, review pairs). A merge that would put two
    different domains in one cluster is refused, so transitive merges cannot
    break the domain rule.
    """
    parent = list(range(len(entities)))
    domains: dict[int, set[str]] = {
        i: ({e.domain} if e.domain else set()) for i, e in enumerate(entities)
    }

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> bool:
        ri, rj = find(i), find(j)
        if ri == rj:
            return True
        if domains[ri] and domains[rj] and domains[ri] != domains[rj]:
            return False
        parent[rj] = ri
        domains[ri] |= domains[rj]
        return True

    buckets: dict[str, list[int]] = defaultdict(list)
    for i, entity in enumerate(entities):
        for block in _blocks(entity):
            buckets[block].append(i)

    seen: set[tuple[int, int]] = set()
    review: list[tuple[int, int, float, str]] = []
    for members in buckets.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                i, j = members[x], members[y]
                if (i, j) in seen:
                    continue
                seen.add((i, j))
                decision, sim, reason = decide(entities[i], entities[j], merge_at, review_from)
                if decision == "merge":
                    if not union(i, j):
                        review.append((i, j, sim, "would join two different domains"))
                elif decision == "review":
                    review.append((i, j, sim, reason))

    groups: dict[int, list[int]] = defaultdict(list)
    for i in range(len(entities)):
        groups[find(i)].append(i)
    # Pairs that ended up merged anyway (via another path) are not review items.
    review = [r for r in review if find(r[0]) != find(r[1])]
    return list(groups.values()), review
