"""Jurisdiction rules engine. Reads config/jurisdiction_rules.yaml (owned by Legal);
a rule change is a YAML change, never a code change. NOT legal advice."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import yaml

from ..settings import TenantPolicy, get_account_cfg

CAVEAT = "Rules are a draft summary for the sandbox and are not legal advice."


@dataclass
class Decision:
    allowed: bool
    basis: str | None          # the lawful basis found, None if none applies
    law: str
    reason: str


@lru_cache
def rules() -> dict[str, Any]:
    cfg = get_account_cfg()
    return yaml.safe_load(cfg.path(cfg.contacts.jurisdiction_rules).read_text())


def rule_for(country: str, channel: str) -> tuple[dict[str, Any], str]:
    data = rules()
    entry = data["countries"].get((country or "").upper())
    if entry is None:
        return data["default"][channel], data["default"][channel].get("law", "unknown")
    return entry[channel], entry.get("law", country)


def decide(country: str, channel: str, tenant: TenantPolicy, consent_status: str,
           published_on_company_site: bool = False) -> Decision:
    rule, law = rule_for(country, channel)
    if not rule.get("allowed", False):
        return Decision(False, None, law, f"{channel} outreach is not allowed under {law}")
    need = rule["basis_required"]
    if consent_status == "opted_out":
        return Decision(False, None, law, "the person opted out")
    if need == "legitimate_interest":
        if country.upper() in tenant.legitimate_interest_assessments or \
                (rule.get("requirements") and "lia_on_file" not in rule["requirements"]):
            return Decision(True, "legitimate_interest", law, f"legitimate interest (LIA on file) under {law}")
        return Decision(False, None, law, f"{law} needs a legitimate-interest assessment for "
                                          f"{country.upper()}; none is on file for this tenant")
    if need == "consent":
        if consent_status == "granted":
            return Decision(True, "consent", law, f"recorded consent under {law}")
        return Decision(False, None, law, f"{law} needs recorded consent; none on file")
    if need == "business_contact":
        return Decision(True, "business_contact", law, f"business contact information under {law}")
    if need == "opt_out":
        return Decision(True, "opt_out_model", law, f"permitted with unsubscribe under {law}")
    if need == "consent_or_published":
        if consent_status == "granted":
            return Decision(True, "consent", law, f"recorded consent under {law}")
        if published_on_company_site:
            return Decision(True, "conspicuous_publication", law,
                            f"address conspicuously published by the company ({law})")
        return Decision(False, None, law, f"{law} needs consent or conspicuous publication")
    return Decision(False, None, law, f"unknown basis '{need}' in rules: treated as not allowed")
