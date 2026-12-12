"""Track B workflow: discover -> validate -> classify -> store (encrypted) -> verify
-> suppression -> consent -> jurisdiction -> contactable()."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from ..company_directory import Company
from ..crawl import Page
from ..crypto import email_hash, encrypt, mask_email, mask_phone
from ..llm_gateway import LLMGateway
from ..permissions import ScopedStore, ScopedTools
from ..schemas import (AccountInput, Blocked, Contact, ContactSourceRef, ContactsOutput,
                       ContactsStats, Verification)
from ..settings import AccountCfg, TenantPolicy
from ..store import now
from . import discover, jurisdiction, titles, verify
from .contactable import contactable


class SourcePolicyError(ValueError):
    pass


def check_sources(requested: list[str], cfg: AccountCfg) -> None:
    c = cfg.contacts
    bad = [s for s in requested if s in c.forbidden_sources]
    if bad:
        raise SourcePolicyError(f"forbidden contact source(s): {', '.join(bad)}")
    unknown = [s for s in requested if s not in c.authorised_sources]
    if unknown:
        raise SourcePolicyError(f"not an authorised contact source: {', '.join(unknown)}")


def _contact_id(tenant_id: str, company_id: str, key: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"a2:{tenant_id}:{company_id}:{key}"))


def run_contacts(company: Company, pages: list[Page], inp: AccountInput, cfg: AccountCfg,
                 tenant: TenantPolicy, tools: ScopedTools, store: ScopedStore,
                 gateway: LLMGateway) -> ContactsOutput:
    check_sources(inp.sources, cfg)
    stats = ContactsStats()
    cands: list[discover.Candidate] = []
    if "licensed_contact_api" in inp.sources and company.domain:
        cands += discover.from_licensed_api(tools, company.domain)
    if "company_website" in inp.sources:
        cands += discover.from_leadership_pages(pages)
    cands = discover.merge(cands)
    stats.discovered = len(cands)
    gateway.forbidden_terms = [c.full_name for c in cands]

    blocked: list[Blocked] = []
    contacts: list[Contact] = []
    verifications: list[Verification] = []
    mx_cache: dict[str, dict] = {}
    tenant_id = store.tenant_id

    for cand in cands:
        rejections = discover.validate(cand, company.domain, cfg.contacts)
        tr = titles.classify(cand.title, gateway, cfg.contacts.target_roles)
        if tr.method == "llm":
            stats.llm_title_calls += 1
        key = discover.name_key(cand.full_name)
        cid = _contact_id(tenant_id, company.id, key)
        for r in rejections:
            blocked.append(Blocked(contact_id=cid if tr.target_role else None, full_name=r.full_name,
                                   title=r.title, reason=r.reason, detail=r.detail))
        stats.rejected += len(rejections)
        if not tr.target_role or tr.target_role not in inp.target_roles:
            stats.non_target += 1
            continue

        country = (cand.country or company.country or "").upper()
        ehash = email_hash(cand.email) if cand.email else None
        status = "none"
        if cand.email and ehash:
            status, steps = verify.verify(cand.email, ehash, tools, store,
                                          cfg.contacts.verification_cache_days, mx_cache)
            for st in steps:
                verifications.append(Verification(contact_id=cid, method=st.method, result=st.result,
                                                   provider_ref=st.provider_ref,
                                                   verified_at=datetime.now(UTC)))
        stats.verified += status == "verified"

        suppressed = False
        consent = "none"
        if ehash:
            call = tools.call_with_retry("suppression-service", tenant_id=tenant_id,
                                         email_hashes=[ehash])
            # fail CLOSED: if the suppression service cannot answer, treat as suppressed
            suppressed = bool((call.result or {}).get(ehash, True)) if call.ok else True
            rows = store.select("consent_records", {"email_hash": ehash}, order_by="seq DESC")
            if rows:
                consent = "opted_out" if rows[0]["status"] in ("opted_out", "withdrawn") else "granted"
            if suppressed:
                blocked.append(Blocked(contact_id=cid, full_name=cand.full_name, title=cand.title,
                                       reason="opted_out" if consent == "opted_out" else "suppressed",
                                       detail="on the platform suppression list"))
        decision = jurisdiction.decide(country, "email", tenant, consent)
        ok, reasons = contactable(bool(cand.email), status, suppressed, consent, decision)
        stats.contactable += ok

        sources = [ContactSourceRef(source_code=s["source_code"], source_ref=s["source_ref"],
                                    source_url=s["source_url"],
                                    collected_at=datetime.fromisoformat(s["collected_at"].replace("Z", "+00:00")))
                   for s in cand.sources]
        enc = encrypt(cand.email)
        contacts.append(Contact(
            id=cid, full_name=cand.full_name, title=cand.title, department=tr.department,
            seniority=tr.seniority, target_role=tr.target_role, title_confidence=tr.confidence,
            title_method=tr.method, business_email_encrypted=enc,
            business_email_masked=mask_email(cand.email), email_hash=ehash,
            phone_masked=mask_phone(cand.phone), jurisdiction=country, email_status=status,
            consent_status=consent, lawful_basis=decision.basis if ok else None,
            contactable=ok, contactable_reasons=reasons, sources=sources,
        ))
        with store.transaction():
            ts = now()
            existing = store.select("contacts", {"id": cid})
            store.insert("contacts", {
                "id": cid, "company_id": company.id, "name_key": key, "full_name": cand.full_name,
                "title": cand.title, "department": tr.department, "seniority": tr.seniority,
                "target_role": tr.target_role, "title_confidence": tr.confidence,
                "title_method": tr.method, "email_encrypted": enc, "email_hash": ehash,
                "email_masked": mask_email(cand.email), "phone_encrypted": encrypt(cand.phone),
                "phone_masked": mask_phone(cand.phone), "jurisdiction": country,
                "email_status": status, "created_at": existing[0]["created_at"] if existing else ts,
                "updated_at": ts,
            }, upsert=True)
            for s in sources:
                store.insert("contact_sources", {"contact_id": cid, "source_code": s.source_code,
                                                 "source_ref": s.source_ref, "source_url": s.source_url,
                                                 "collected_at": s.collected_at.isoformat()}, upsert=True)
            for v in verifications:
                if v.contact_id == cid and v.method != "cache" and ehash:
                    store.insert("contact_verifications", {
                        "contact_id": cid, "email_hash": ehash, "method": v.method,
                        "result": v.result, "provider_ref": v.provider_ref,
                        "verified_at": v.verified_at.isoformat()})

    order = {r: i for i, r in enumerate(cfg.contacts.target_roles)}
    contacts.sort(key=lambda c: (not c.contactable, order.get(c.target_role or "", 99), c.full_name))
    return ContactsOutput(status="completed", contacts=contacts, verifications=verifications,
                          blocked=blocked, stats=stats)
