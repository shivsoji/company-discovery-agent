"""Email verification ladder (§4.6): syntax -> MX -> provider -> status. Cached.

  syntax    local regex
  mx        the ONE real integration: email-dns-check (MCP server, DNS MX lookup of the
            DOMAIN only; the address never leaves the process). Reserved test domains
            (.example etc.) never resolve, so for those the sandbox provider decides.
  provider  email-verification-provider (sandbox). deliverable -> verified,
            undeliverable -> invalid, catch_all -> risky, unknown -> unknown
  cache     a verification younger than contacts.verification_cache_days is reused
Every step is appended to contact_verifications (history, never overwritten).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ..permissions import ScopedStore, ScopedTools
from .discover import _EMAIL_SYNTAX

PROVIDER_STATUS = {"deliverable": "verified", "undeliverable": "invalid", "catch_all": "risky",
                   "unknown": "unknown"}


@dataclass
class Step:
    method: str
    result: str
    provider_ref: str | None = None


def cached(store: ScopedStore, ehash: str, days: int) -> str | None:
    rows = store.select("contact_verifications", {"email_hash": ehash}, order_by="verified_at DESC")
    for r in rows:
        if r["method"] in ("provider", "mx") and r["result"] in ("verified", "invalid", "risky", "unknown"):
            if datetime.now(UTC) - datetime.fromisoformat(r["verified_at"]) < timedelta(days=days):
                return r["result"]
            return None
    return None


def verify(email: str, ehash: str, tools: ScopedTools, store: ScopedStore, cache_days: int,
           mx_cache: dict[str, dict]) -> tuple[str, list[Step]]:
    hit = cached(store, ehash, cache_days)
    if hit:
        return hit, [Step("cache", hit)]
    steps: list[Step] = []
    if not _EMAIL_SYNTAX.match(email):
        return "invalid", [Step("syntax", "invalid")]
    steps.append(Step("syntax", "ok"))

    domain = email.split("@", 1)[1]
    if domain not in mx_cache:                       # one DNS lookup per domain per run
        call = tools.call_with_retry("email-dns-check", domain=domain)
        mx_cache[domain] = call.result if call.ok else {"error": call.error}
    mx = mx_cache[domain]
    if "error" in mx:
        steps.append(Step("mx", "unknown", "dns error"))
        return "unknown", steps
    if mx.get("reserved_test_domain"):
        steps.append(Step("mx", "reserved_test_domain"))
    elif not (mx.get("has_mx") or mx.get("implicit_mx")):
        steps.append(Step("mx", "invalid", "no MX or A record"))
        return "invalid", steps
    else:
        steps.append(Step("mx", "ok", ",".join(mx.get("mx", [])[:2]) or None))

    call = tools.call_with_retry("email-verification-provider", email=email)
    if not call.ok:
        steps.append(Step("provider", "unknown", call.error))
        return "unknown", steps
    verdict = (call.result or {}).get("result", "unknown")
    status = PROVIDER_STATUS.get(verdict, "unknown")
    steps.append(Step("provider", status, (call.result or {}).get("provider_ref")))
    return status, steps
