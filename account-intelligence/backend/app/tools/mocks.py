"""Mocked tools — Account Intelligence sandbox.

Each returns the same shape the real system would. Every mock reads a SYNTHETIC
fixture in app/account/fixtures/ (reserved .example domains, invented people).
The ONE real integration (email-dns-check) also has an offline stand-in here; the
registry uses it only when AGENT_MODE=offline.
"""
from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "account" / "fixtures"
_FLAKY_SEEN: set[str] = set()


@lru_cache
def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text())


def reset_flaky() -> None:
    _FLAKY_SEEN.clear()


def website_crawler(domain: str, **_: Any) -> dict[str, Any]:
    site = _load("website_crawl.json").get(domain.lower())
    return {"domain": domain, "pages": list(site["pages"]) if site else []}


def licensed_contact_api(domain: str, **_: Any) -> dict[str, Any]:
    recs = [r for r in _load("licensed_contacts.json")["records"]
            if r["company_domain"] == domain.lower()]
    return {"domain": domain, "records": recs, "licence": "sandbox"}


def email_verification_provider(email: str, **_: Any) -> dict[str, Any]:
    data = _load("verification_provider.json")
    email = email.lower()
    if email in data.get("flaky", []) and email not in _FLAKY_SEEN:
        _FLAKY_SEEN.add(email)
        raise RuntimeError("verification provider temporarily unavailable (503)")
    return {"result": data["results"].get(email, "unknown"),
            "provider_ref": "sbx-" + hashlib.sha256(email.encode()).hexdigest()[:10]}


def suppression_service(tenant_id: str, email_hashes: list[str], **_: Any) -> dict[str, bool]:
    from ..account.orchestrator import get_store
    from ..account.platform import check

    return check(get_store(), tenant_id, email_hashes)


def email_dns_check(domain: str, **_: Any) -> dict[str, Any]:
    from mcp_servers.email_dns_check import is_reserved, normalise_domain

    d = normalise_domain(domain)
    override = _load("dns_offline.json")["overrides"].get(d)
    base = {"domain": d, "reserved_test_domain": False, "has_mx": False, "implicit_mx": False,
            "null_mx": False, "mx": [], "exists": True, "offline": True}
    if override:
        return {**base, **override}
    if is_reserved(d):
        return {**base, "reserved_test_domain": True, "exists": False}
    return {**base, "has_mx": True, "mx": [f"mx.{d}"]}     # offline: assume public domains accept mail


MOCK_TOOLS = {
    "website-crawler": website_crawler,
    "licensed-contact-api": licensed_contact_api,
    "email-verification-provider": email_verification_provider,
    "suppression-service": suppression_service,
    "email-dns-check": email_dns_check,
}
