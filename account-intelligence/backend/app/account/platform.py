"""Platform services A2 DEPENDS ON but does not own (§4.6): suppression and consent.

suppression is checked at THREE points in the real platform: before research (A2),
before scheduling (Outreach) and immediately before send (Delivery). This module is
the sandbox version of that service so the opt-out -> cancel path can be tested end
to end: opt_out() appends a consent record, adds the hash to the suppression list,
and cancels every scheduled message to that address IMMEDIATELY.

Consent records are append-only (the database refuses UPDATE and DELETE).
"""
from __future__ import annotations

import json
import uuid

from .crypto import email_hash
from .settings import get_account_cfg
from .store import Store, now


def latest_consent(store: Store, tenant_id: str, ehash: str) -> dict | None:
    rows = store.select("consent_records", tenant_id, {"email_hash": ehash}, order_by="seq DESC")
    return rows[0] if rows else None


def consent_status(store: Store, tenant_id: str, ehash: str) -> str:
    row = latest_consent(store, tenant_id, ehash)
    if not row:
        return "none"
    return "opted_out" if row["status"] in ("opted_out", "withdrawn") else "granted"


def record_consent(store: Store, tenant_id: str, ehash: str, status: str, evidence: str,
                   basis: str | None = "consent", at: str | None = None) -> None:
    store.insert("consent_records", tenant_id, {"email_hash": ehash, "status": status,
                                                "basis": basis, "evidence": evidence,
                                                "recorded_at": at or now()})


def is_suppressed(store: Store, tenant_id: str, ehash: str) -> bool:
    return bool(store.select("suppression_list", tenant_id, {"email_hash": ehash}))


def schedule_message(store: Store, tenant_id: str, ehash: str, when: str) -> str:
    """Stand-in for the Outreach agent scheduling a message (A2 never does this)."""
    if is_suppressed(store, tenant_id, ehash):
        raise PermissionError("address is suppressed; nothing may be scheduled")
    mid = str(uuid.uuid4())
    store.insert("scheduled_messages", tenant_id, {"id": mid, "email_hash": ehash,
                                                   "status": "scheduled", "scheduled_for": when})
    return mid


def opt_out(store: Store, tenant_id: str, email: str, evidence: str) -> int:
    """Opt-out: append record, suppress, cancel scheduled messages. Returns cancelled count."""
    ehash = email_hash(email)
    with store.transaction():
        record_consent(store, tenant_id, ehash, "opted_out", evidence)
        store.insert("suppression_list", tenant_id, {"email_hash": ehash, "reason": "opted_out",
                                                     "added_at": now()}, upsert=True)
        cancelled = 0
        for msg in store.select("scheduled_messages", tenant_id,
                                {"email_hash": ehash, "status": "scheduled"}):
            cancelled += store.update("scheduled_messages", tenant_id, {"id": msg["id"]},
                                      {"status": "cancelled", "cancelled_reason": "opted_out"})
    return cancelled


def check(store: Store, tenant_id: str, email_hashes: list[str]) -> dict[str, bool]:
    return {h: is_suppressed(store, tenant_id, h) for h in email_hashes}


def seed_sandbox(store: Store, tenant_id: str) -> None:
    """Loads synthetic consent/suppression for the sandbox tenant once."""
    if tenant_id != get_account_cfg().sandbox_tenant:
        return
    if store.select("consent_records", tenant_id) or store.select("suppression_list", tenant_id):
        return
    path = get_account_cfg().path("app/account/fixtures/consent_seed.json")
    data = json.loads(path.read_text())
    for c in data["consent"]:
        record_consent(store, tenant_id, email_hash(c["email"]), c["status"], c["evidence"],
                       c.get("basis"), c["recorded_at"])
        if c["status"] == "opted_out":
            store.insert("suppression_list", tenant_id, {"email_hash": email_hash(c["email"]),
                                                         "reason": "opted_out", "added_at": now()},
                         upsert=True)
    for s in data["suppression"]:
        store.insert("suppression_list", tenant_id, {"email_hash": email_hash(s["email"]),
                                                     "reason": s["reason"], "added_at": now()},
                     upsert=True)
