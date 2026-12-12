"""Licence guard + per-country source strategy (§3.1 MUST, §3.6 week 5).

Runs BEFORE any job starts. A disallowed or forbidden source is refused with a
policy error; it is never silently dropped.
"""
from __future__ import annotations

from .settings import DiscoveryCfg


class PolicyError(PermissionError):
    """A request the licence or platform terms do not allow."""


def licensed_sources(cfg: DiscoveryCfg, tenant_id: str) -> list[str]:
    return list(cfg.licences.get(tenant_id, []))


def check_licence(cfg: DiscoveryCfg, tenant_id: str, requested: list[str]) -> None:
    allowed = set(licensed_sources(cfg, tenant_id))
    for code in requested:
        if code in cfg.forbidden_sources:
            raise PolicyError(f"'{code}' is a restricted platform whose terms forbid automated collection")
        if code not in cfg.sources:
            raise PolicyError(f"'{code}' is not a known connector")
        if code not in allowed:
            raise PolicyError(f"'{code}' is not licensed for this tenant")


def plan(
    cfg: DiscoveryCfg, tenant_id: str, countries: list[str], requested: list[str] | None
) -> dict[str, list[str]]:
    """country -> ordered connector codes to query.

    requested=None: use the country strategy, limited to licensed sources.
    requested=[...]: licence-checked first, then used where they cover the country.
    """
    allowed = set(licensed_sources(cfg, tenant_id))
    if requested:
        check_licence(cfg, tenant_id, requested)
    out: dict[str, list[str]] = {}
    for country in countries:
        strategy = cfg.country_strategy.get(country) or cfg.country_strategy.get("*", [])
        if requested:
            ordered = [c for c in strategy if c in requested]
            ordered += [c for c in requested if c not in ordered]
        else:
            ordered = list(strategy)
        out[country] = [
            c for c in ordered
            if c in allowed and cfg.sources[c].tool and cfg.sources[c].covers(country)
        ]
    return out


def sources_in(plan_: dict[str, list[str]]) -> list[str]:
    seen: dict[str, None] = {}
    for codes in plan_.values():
        for code in codes:
            seen[code] = None
    return list(seen)
