"""Merge a cluster of records into one company, with a confidence score (§3.7).

  value of a field   = the value from the most reliable source that states it
  confidence         = weighted mean of source reliability (weight = fields supplied)
                       x field agreement (share of multi-source fields where all agree)

A field no source states stays empty. Nothing is inferred here.
"""
from __future__ import annotations

from dataclasses import dataclass

from .normalise import COMPANY_FIELDS, name_key


@dataclass
class SourceValues:
    """One source's statement about a company: what it said, how reliable it is."""
    source_code: str
    source_ref: str
    reliability: float
    values: dict[str, object]


@dataclass
class Merged:
    values: dict[str, object]
    confidence: float
    agreement: float
    conflicts: list[str]


def _comparable(field: str, value: object) -> object:
    return name_key(str(value)) if field == "name" else value


def merge(statements: list[SourceValues]) -> Merged:
    if not statements:
        raise ValueError("cannot merge zero statements")
    ordered = sorted(statements, key=lambda s: s.reliability, reverse=True)

    values: dict[str, object] = {}
    multi, agree = 0, 0
    conflicts: list[str] = []
    for fld in COMPANY_FIELDS:
        stated = [s for s in ordered if s.values.get(fld) not in (None, "")]
        if not stated:
            continue
        values[fld] = stated[0].values[fld]
        distinct_sources = {(s.source_code, s.source_ref) for s in stated}
        if len(distinct_sources) > 1 and fld not in ("website", "registry_id"):
            multi += 1
            if len({_comparable(fld, s.values[fld]) for s in stated}) == 1:
                agree += 1
            else:
                conflicts.append(fld)

    weights = [(s.reliability, sum(1 for v in s.values.values() if v not in (None, ""))) for s in statements]
    total = sum(n for _, n in weights) or 1
    weighted_mean = sum(r * n for r, n in weights) / total
    agreement = agree / multi if multi else 1.0
    return Merged(
        values=values,
        confidence=round(weighted_mean * agreement, 3),
        agreement=round(agreement, 3),
        conflicts=conflicts,
    )
