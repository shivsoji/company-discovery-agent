"""A1 -> A2 handoff: read the companies Company Discovery wrote.

Input rule (§4.4): company_id must exist in A1 output with >= 1 source.
Modes (agent.yaml account.company_directory.mode):
  a1_db     - read A1's SQLite store directly (read-only), the live monorepo path
  snapshot  - the checked-in A1 snapshot (fixtures/a1_snapshot.json), for CI and tests
  auto      - a1_db when the file exists, else snapshot
The A1 values are the AUTHORITATIVE facts table injected into Track A (§4.7).
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from .settings import get_account_cfg, get_account_env

FACT_FIELDS = ["name", "country", "city", "domain", "website", "industry_id", "founded_year",
               "employee_band", "revenue_band", "registry_id", "status"]
INDUSTRY_LABELS = {
    "manufacturing": "Manufacturing", "software": "Software", "it_services": "IT services",
    "logistics": "Logistics", "healthcare": "Healthcare", "retail": "Retail",
    "financial_services": "Financial services", "fintech": "Fintech", "energy": "Energy",
    "construction": "Construction", "education": "Education", "hospitality": "Hospitality",
}
_SUFFIX = re.compile(r"\b(private limited|pvt\.? ltd\.?|pte\.? ltd\.?|limited|ltd\.?|llc|fz llc|fze|plc|inc\.?)\b",
                     re.IGNORECASE)


@dataclass
class Fact:
    id: str                     # citation id, e.g. f.founded_year
    field: str
    value: Any
    source_code: str
    source_url: str


@dataclass
class Company:
    id: str
    tenant_id: str
    name: str
    country: str
    domain: str | None
    row: dict[str, Any]
    sources: list[dict[str, Any]] = field(default_factory=list)

    @property
    def facts(self) -> list[Fact]:
        """One fact per non-empty A1 field, attributed to the most reliable source that gave it."""
        out = []
        for f in FACT_FIELDS:
            value = self.row.get(f)
            if value in (None, ""):
                continue
            src = next((s for s in sorted(self.sources, key=lambda s: -float(s.get("confidence") or 0))
                        if f in json.loads(s.get("fields_json") or "[]")), None)
            src = src or (self.sources[0] if self.sources else {})
            out.append(Fact(id=f"f.{f}", field=f, value=value,
                            source_code=src.get("source_code", "company_discovery"),
                            source_url=src.get("source_url", "a1://companies/" + self.id)))
        return out


class CompanyNotFound(LookupError):
    pass


class AmbiguousCompany(LookupError):
    def __init__(self, candidates: list[str]):
        super().__init__("; ".join(candidates))
        self.candidates = candidates


def _key(name: str) -> str:
    name = _SUFFIX.sub(" ", name.lower())
    return " ".join(re.findall(r"[a-z0-9]+", name))


class CompanyDirectory:
    def __init__(self, companies: list[dict[str, Any]], sources: list[dict[str, Any]], origin: str):
        self.origin = origin
        self._rows = companies
        self._sources: dict[str, list[dict[str, Any]]] = {}
        for s in sources:
            self._sources.setdefault(s["company_id"], []).append(s)

    def _make(self, row: dict[str, Any]) -> Company:
        return Company(id=row["id"], tenant_id=row["tenant_id"], name=row["name"],
                       country=row["country"], domain=row.get("domain"), row=row,
                       sources=self._sources.get(row["id"], []))

    def get(self, tenant_id: str, company_id: str) -> Company:
        for row in self._rows:
            if row["tenant_id"] == tenant_id and row["id"] == company_id:
                company = self._make(row)
                if not company.sources:
                    raise CompanyNotFound(f"company {company_id} has no A1 source; A2 needs >= 1")
                return company
        raise CompanyNotFound(f"company {company_id} is not in Company Discovery output for this tenant")

    def find(self, tenant_id: str, text: str) -> Company:
        """Name in free text -> one company. Longest exact key match wins; ties are ambiguous."""
        hay = " " + _key(text) + " "
        hits = []
        for row in self._rows:
            if row["tenant_id"] != tenant_id:
                continue
            key = _key(row["name"])
            if key and f" {key} " in hay:
                hits.append((len(key), row))
        if not hits:
            # fall back: a distinctive prefix ("Kaveri Infotech") matching several names is ambiguous
            words = hay.split()
            for row in self._rows:
                if row["tenant_id"] != tenant_id:
                    continue
                key = _key(row["name"]).split()
                if len(key) >= 2 and " ".join(key[:2]) in " ".join(words):
                    hits.append((2, row))
            if len(hits) > 1:
                raise AmbiguousCompany(sorted(r["name"] for _, r in hits))
        if not hits:
            raise CompanyNotFound("no company in Company Discovery output matches that name")
        best = max(h[0] for h in hits)
        top = [r for n, r in hits if n == best]
        if len(top) > 1:
            raise AmbiguousCompany(sorted(r["name"] for r in top))
        return self.get(tenant_id, top[0]["id"])

    def all(self, tenant_id: str) -> list[Company]:
        return [self._make(r) for r in self._rows if r["tenant_id"] == tenant_id]


def _from_db(path: Path) -> CompanyDirectory:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        companies = [dict(r) for r in conn.execute("SELECT * FROM companies")]
        sources = [dict(r) for r in conn.execute("SELECT * FROM company_sources")]
    finally:
        conn.close()
    return CompanyDirectory(companies, sources, origin=f"a1_db:{path.name}")


def _from_snapshot(path: Path) -> CompanyDirectory:
    data = json.loads(path.read_text())
    return CompanyDirectory(data["companies"], data["company_sources"], origin="a1_snapshot")


@lru_cache
def get_directory() -> CompanyDirectory:
    cfg = get_account_cfg().company_directory
    env = get_account_env()
    db = get_account_cfg().path(env.a1_db_path or cfg.a1_db_path) if (env.a1_db_path or cfg.a1_db_path) else None
    mode = cfg.mode
    if mode == "a1_db" or (mode == "auto" and db is not None and db.exists()):
        if db is None or not db.exists():
            raise FileNotFoundError(f"A1 database not found at {db}")
        return _from_db(db)
    return _from_snapshot(get_account_cfg().path(cfg.snapshot))


def industry_label(industry_id: str | None) -> str | None:
    if not industry_id:
        return None
    return INDUSTRY_LABELS.get(industry_id, industry_id.replace("_", " ").capitalize())
