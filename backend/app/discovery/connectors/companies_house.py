"""UK Companies House: the agent's ONE real integration (free public API).

Docs: https://developer-specs.company-information.service.gov.uk/
      companies-house-public-data-api/reference/search/advanced-company-search

  GET /advanced-search/companies
      company_status, incorporated_from, incorporated_to, location,
      sic_codes (comma-separated), company_name_includes, size, start_index
  Auth: HTTP Basic, API key as the username, empty password.
  Rate limit: 600 requests / 5 minutes per key. 429 on breach.

Live calls go through the MCP server (mcp_servers/companies_house_read.py).
In offline mode the same mapping runs over a fixture of API-shaped items, so
the mapping code is tested without a key.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .. import taxonomy
from ..allowlist import check as allowlist_check
from ..schemas import ICPCriteria, RawRecord
from ..settings import get_discovery_cfg, get_discovery_env
from .base import Connector

PUBLIC_PAGE = "https://find-and-update.company-information.service.gov.uk/company/{number}"
_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sandbox_companies.json"


class RateLimiter:
    """Sliding window: at most `limit` calls per `window` seconds."""

    def __init__(self, limit: int = 600, window: float = 300.0) -> None:
        self.limit, self.window = limit, window
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            while self._calls and now - self._calls[0] > self.window:
                self._calls.popleft()
            if len(self._calls) >= self.limit:
                time.sleep(self.window - (now - self._calls[0]))
            self._calls.append(time.monotonic())


_LIMITER = RateLimiter()


class CompaniesHouseClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        allowlist: list[str],
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 3,
        backoff: float = 0.5,
        limiter: RateLimiter = _LIMITER,
    ) -> None:
        if not api_key:
            raise PermissionError("COMPANIES_HOUSE_API_KEY is not set")
        allowlist_check(base_url, allowlist)
        self.base_url = base_url.rstrip("/")
        self.max_retries, self.backoff, self.limiter = max_retries, backoff, limiter
        self.http = httpx.Client(
            auth=(api_key, ""), timeout=15.0, transport=transport,
            headers={"Accept": "application/json"},
        )

    def advanced_search(self, params: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/advanced-search/companies"
        last: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self.limiter.acquire()
            try:
                resp = self.http.get(url, params=params)
            except httpx.TransportError as exc:
                last = exc
            else:
                if resp.status_code == 404:  # advanced search answers 404 for "no matches"
                    return {"items": [], "hits": 0}
                if resp.status_code == 401:
                    raise PermissionError("Companies House rejected the API key")
                if resp.status_code == 429 or resp.status_code >= 500:
                    last = httpx.HTTPStatusError(
                        f"Companies House {resp.status_code}", request=resp.request, response=resp
                    )
                    retry_after = resp.headers.get("Retry-After")
                    if retry_after and retry_after.isdigit() and attempt < self.max_retries:
                        time.sleep(min(float(retry_after), 10.0))
                        continue
                else:
                    resp.raise_for_status()
                    return resp.json()
            if attempt < self.max_retries:
                time.sleep(self.backoff * (2**attempt))
        raise RuntimeError(f"Companies House unavailable after {self.max_retries + 1} attempts: {last}")


def build_params(criteria: ICPCriteria, limit: int) -> list[dict[str, Any]]:
    """ICP -> one advanced-search query per GB city (or one with no location)."""
    base: dict[str, Any] = {"company_status": "active", "size": min(limit, 5000)}
    if criteria.founded_after is not None:
        base["incorporated_from"] = f"{criteria.founded_after + 1}-01-01"
    if criteria.founded_before is not None:
        base["incorporated_to"] = f"{criteria.founded_before - 1}-12-31"
    codes: list[str] = []
    for ind in criteria.industries:
        codes += taxonomy.INDUSTRIES[ind]["ch_query_codes"]
    if codes:
        base["sic_codes"] = ",".join(dict.fromkeys(codes))
    if criteria.keywords:
        base["company_name_includes"] = criteria.keywords[0]
    gb_cities = []
    for raw in criteria.states_or_cities:
        city = taxonomy.canonical_city(raw)
        if city and city[1] in (None, "GB"):
            gb_cities.append(city[0])
    if not gb_cities:
        return [base]
    return [{**base, "location": city} for city in gb_cities]


def map_item(item: dict[str, Any], collected_at: datetime, synthetic: bool) -> RawRecord:
    """One advanced-search item -> RawRecord. Only what the registry states."""
    address = item.get("registered_office_address") or {}
    number = str(item["company_number"])
    return RawRecord(
        source_code="companies_house",
        source_ref=number,
        source_url=PUBLIC_PAGE.format(number=number),
        collected_at=collected_at,
        synthetic=synthetic,
        fields={
            "name": item.get("company_name"),
            "country": "GB",
            "city": address.get("locality"),
            "sic_codes": item.get("sic_codes") or [],
            "date_of_creation": item.get("date_of_creation"),
            "registry_id": number,
        },
    )


class CompaniesHouseConnector(Connector):
    code = "companies_house"

    def __init__(self, client: CompaniesHouseClient | None = None) -> None:
        self._client = client

    @property
    def client(self) -> CompaniesHouseClient:
        if self._client is None:
            env, cfg = get_discovery_env(), get_discovery_cfg()
            self._client = CompaniesHouseClient(
                env.companies_house_api_key, env.companies_house_base_url, cfg.fetch_allowlist
            )
        return self._client

    def authenticate(self) -> None:
        _ = self.client

    def capabilities(self) -> dict[str, Any]:
        return {
            "countries": ["GB"],
            "filters": ["industries (SIC)", "founded range", "city", "keyword"],
            "fields": ["name", "city", "industry (SIC)", "founded_year", "registry_id"],
            "missing": ["domain", "employee_band", "revenue_band"],
        }

    def search(self, criteria: ICPCriteria, countries: list[str], limit: int) -> Iterator[RawRecord]:
        if "GB" not in countries:
            return
        now = datetime.now(UTC)
        seen: set[str] = set()
        for params in build_params(criteria, limit):
            for item in self.client.advanced_search(params).get("items", []):
                if item.get("company_number") in seen:
                    continue
                seen.add(item["company_number"])
                yield map_item(item, now, synthetic=False)

    def fetch_detail(self, source_ref: str) -> RawRecord | None:
        return None  # GET /company/{number} — stretch goal


class CompaniesHouseFixture(Connector):
    """Offline stand-in: API-shaped fixture items, filtered the way the API filters."""

    code = "companies_house"
    synthetic = True

    def capabilities(self) -> dict[str, Any]:
        return CompaniesHouseConnector().capabilities()

    def search(self, criteria: ICPCriteria, countries: list[str], limit: int) -> Iterator[RawRecord]:
        if "GB" not in countries:
            return
        items = json.loads(_FIXTURE.read_text())["companies_house_items"]
        collected = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
        seen: set[str] = set()
        for params in build_params(criteria, limit):
            codes = set(params.get("sic_codes", "").split(",")) - {""}
            for item in items:
                if item["company_status"] != params["company_status"]:
                    continue
                created = item["date_of_creation"]
                if "incorporated_from" in params and created < params["incorporated_from"]:
                    continue
                if "incorporated_to" in params and created > params["incorporated_to"]:
                    continue
                if codes and not codes & set(item["sic_codes"]):
                    # The fixture uses a few codes outside the query lists; fall
                    # back to the division so the stand-in is not stricter than intended.
                    ind = taxonomy.industry_from_sic(item["sic_codes"])
                    if ind not in criteria.industries:
                        continue
                loc = params.get("location")
                if loc and (item["registered_office_address"].get("locality") or "").lower() != loc.lower():
                    continue
                kw = params.get("company_name_includes")
                if kw and kw.lower() not in item["company_name"].lower():
                    continue
                if item["company_number"] in seen:
                    continue
                seen.add(item["company_number"])
                yield map_item(item, collected, synthetic=True)
