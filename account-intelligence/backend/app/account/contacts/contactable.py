"""contactable(): one PURE function, no I/O, so every reason is testable (§4.6).

A contact may be handed to Outreach only if ALL hold:
  * a business email exists and verification says 'verified'
  * the address is not on the suppression list and the person has not opted out
  * the jurisdiction rules yield a lawful basis
Every failed condition is returned as a reason, so a person can see WHY.
"""
from __future__ import annotations

from .jurisdiction import Decision


def contactable(has_business_email: bool, email_status: str, suppressed: bool,
                consent_status: str, decision: Decision) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if not has_business_email:
        reasons.append("no_business_email: no business email address on file")
    elif email_status != "verified":
        reasons.append(f"unverified_email: email status is {email_status}")
    if suppressed:
        reasons.append("suppressed: address is on the suppression list")
    if consent_status == "opted_out":
        reasons.append("opted_out: the person opted out")
    if not decision.allowed:
        reasons.append(f"jurisdiction: {decision.reason}")
    if not reasons:
        return True, [f"lawful basis: {decision.reason}"]
    return False, reasons
