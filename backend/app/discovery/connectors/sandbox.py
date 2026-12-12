"""Sandbox connectors: synthetic fixtures standing in for licensed sources.

Each one reads its source's NATIVE shape (MCA export, ACRA export, free-zone
directory, licensed API, website crawl) and maps it to RawRecord, so swapping
a fixture for the real feed is a change to `_load`, not to the mapping.
All data is invented and marked synthetic=True.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import taxonomy
from ..allowlist import check as allowlist_check
from ..normalise import name_key
from ..schemas import ICPCriteria, RawRecord
from ..settings import get_discovery_cfg
from .base import Connector

_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sandbox_companies.json"


@lru_cache
def _load() -> dict[str, list[dict[str, Any]]]:
    return json.loads(_FIXTURE.read_text())


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _prefilter(record: RawRecord, criteria: ICPCriteria, countries: list[str]) -> bool:
    """Approximates server-side filtering. Unknown values pass; the agent
    re-filters after merging, so a missing field is decided there."""
    f = record.fields
    country = taxonomy.country_iso(f.get("country"))
    if country not in countries:
        return False
    if criteria.industries:
        ind = taxonomy.industry_id(f.get("industry"))
        if ind and ind not in criteria.industries:
            return False
    if criteria.keywords:
        name = name_key(f.get("name"))
        if not any(name_key(k) in name for k in criteria.keywords):
            return False
    return True


class _FixtureConnector(Connector):
    synthetic = True
    section: str
    countries: list[str]
    mapper: Callable[[dict[str, Any]], RawRecord]

    def capabilities(self) -> dict[str, Any]:
        return {"countries": self.countries, "synthetic": True, "fixture": self.section}

    def search(self, criteria: ICPCriteria, countries: list[str], limit: int) -> Iterator[RawRecord]:
        allowlist = get_discovery_cfg().fetch_allowlist
        count = 0
        for item in _load()[self.section]:
            record = self.mapper(item)
            allowlist_check(record.source_url, allowlist)
            if _prefilter(record, criteria, countries):
                yield record
                count += 1
                if count >= limit:
                    return


def _mca(item: dict[str, Any]) -> RawRecord:
    return RawRecord(
        source_code="mca_registry_export", source_ref=item["cin"],
        source_url=f"https://mca-export.sandbox.example/company/{item['cin']}",
        collected_at=_ts(item["export_date"]), synthetic=True,
        fields={"name": item["company_name"], "country": "IN",
                "city": item["registered_office_city"], "industry": item["principal_activity"],
                "founded_year": item["date_of_incorporation"], "registry_id": item["cin"]},
    )


def _acra(item: dict[str, Any]) -> RawRecord:
    return RawRecord(
        source_code="acra_registry_export", source_ref=item["uen"],
        source_url=f"https://acra-export.sandbox.example/entity/{item['uen']}",
        collected_at=_ts(item["export_date"]), synthetic=True,
        fields={"name": item["entity_name"], "country": "SG", "city": "Singapore",
                "industry": item["primary_activity"], "founded_year": item["registration_date"],
                "registry_id": item["uen"]},
    )


def _freezone(item: dict[str, Any]) -> RawRecord:
    return RawRecord(
        source_code="uae_freezone_directory", source_ref=item["licence_no"],
        source_url=f"https://freezone-directory.sandbox.example/licence/{item['licence_no']}",
        collected_at=_ts(item["listed_at"]), synthetic=True,
        fields={"name": item["trade_name"], "country": "AE", "city": item["emirate"],
                "industry": item["activity"], "founded_year": item["established"],
                "employees": item["staff"], "domain": item.get("website")},
    )


def _licensed(item: dict[str, Any]) -> RawRecord:
    return RawRecord(
        source_code="licensed_data", source_ref=item["provider_id"],
        source_url=f"https://api.licensed-data.sandbox.example/v1/companies/{item['provider_id']}",
        collected_at=_ts(item["as_of"]), synthetic=True,
        fields={"name": item["company"], "domain": item["website"], "country": item["hq_country"],
                "city": item["hq_city"], "industry": item["industry"],
                "founded_year": item["founded"], "employee_band": item["employee_range"],
                "revenue_band": item["revenue_range"]},
    )


def _web(item: dict[str, Any]) -> RawRecord:
    return RawRecord(
        source_code="web_directory", source_ref=item["site"],
        source_url=item["url"], collected_at=_ts(item["crawled_at"]), synthetic=True,
        fields={"name": item["title"], "domain": item["site"], "country": item["country"],
                "city": item["city"], "industry": item["category"],
                "employees": item.get("employees_text"), "founded_year": item.get("founded_text")},
    )


def _make(code: str, section: str, countries: list[str], mapper: Callable) -> _FixtureConnector:
    cls = type(f"{code.title().replace('_', '')}Connector", (_FixtureConnector,), {})
    conn = cls()
    conn.code, conn.section, conn.countries = code, section, countries
    conn.mapper = mapper  # instance attribute: called unbound
    return conn


SANDBOX_CONNECTORS: dict[str, Connector] = {
    "mca_registry_export": _make("mca_registry_export", "mca_registry_export", ["IN"], _mca),
    "acra_registry_export": _make("acra_registry_export", "acra_registry_export", ["SG"], _acra),
    "uae_freezone_directory": _make("uae_freezone_directory", "uae_freezone_directory", ["AE"], _freezone),
    "licensed_data": _make("licensed_data", "licensed_data", ["*"], _licensed),
    "web_directory": _make("web_directory", "web_directory", ["GB", "IN", "AE"], _web),
}
