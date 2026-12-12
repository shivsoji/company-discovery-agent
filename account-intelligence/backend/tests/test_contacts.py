"""Track B — Contacts."""
from __future__ import annotations

import json
import logging
import sqlite3

import pytest

from app.account import crypto, platform
from app.account.contacts import discover, jurisdiction, titles
from app.account.contacts.contactable import contactable
from app.account.contacts.jurisdiction import Decision
from app.account.llm_gateway import LLMGateway, PromptPolicyError
from app.account.redaction import RedactingFilter, redact
from app.account.settings import TenantPolicy, get_account_cfg


# --- titles ---------------------------------------------------------------------------------
@pytest.mark.parametrize("title,role", [
    ("Managing Director", "ceo_md"), ("Chief Executive Officer", "ceo_md"), ("CTO", "cio_cto"),
    ("Chief Information Officer", "cio_cto"), ("Finance Director", "cfo"),
    ("Chief Digital Officer", "cdo"), ("Plant Head, Chakan", "head_operations"),
    ("Head of Supply Chain", "head_supply_chain"), ("Chief Human Resources Officer", "chro"),
    ("Executive Assistant to the CEO", None), ("Vice President, Operations", "head_operations"),
    ("Former CFO", None),
])
def test_title_rules(title, role):
    result = titles.classify_rules(title)
    assert result is not None and result.target_role == role


def _gateway(**kw):
    return LLMGateway(track="contacts", purposes=["contacts.title"], allowed_tiers=["fast"],
                      max_calls=10, offline_handlers={"contacts.title": titles.offline_title_model}, **kw)


def test_title_fallback_uses_the_model_with_the_title_only():
    gw = _gateway(forbidden_terms=["Priya Nair"])
    result = titles.classify("Director, Group Sourcing & Vendor Management", gw, get_account_cfg().contacts.target_roles)
    assert result.method == "llm" and result.target_role == "head_procurement"
    assert len(gw.records) == 1 and gw.records[0].prompt.rstrip().endswith(
        "Title: Director, Group Sourcing & Vendor Management")
    junior = titles.classify("Lead Data Wrangler", gw, get_account_cfg().contacts.target_roles)
    assert junior.method == "llm" and junior.target_role is None


@pytest.mark.parametrize("prompt", [
    "Title: CEO, reach me at jane@acme.example",
    "Title: Head of IT +44 20 7946 0102",
    "Classify Priya Nair's title: Lead Data Wrangler",
])
def test_gateway_refuses_personal_data_in_track_b_prompts(prompt):
    with pytest.raises(PromptPolicyError):
        _gateway(forbidden_terms=["Priya Nair"]).call("contacts.title", prompt)


def test_gateway_enforces_purpose_and_budget():
    gw = _gateway()
    with pytest.raises(PromptPolicyError):
        gw.call("research.section", "Title: CEO")
    gw.max_calls = 1
    gw.call("contacts.title", "Title: Head of Plant")
    with pytest.raises(RuntimeError, match="budget"):
        gw.call("contacts.title", "Title: Head of Plant")


def test_no_names_emails_or_phones_reach_any_track_b_prompt(run):
    out, _, rec = run("northwind")
    contact_prompts = [r for r in rec if r.track == "contacts"]
    assert contact_prompts, "the fallback classifier should have been used (Lead Data Wrangler)"
    fixture = json.loads((get_account_cfg().path("app/account/fixtures/licensed_contacts.json")).read_text())
    for r in contact_prompts:
        assert r.purpose == "contacts.title"
        for person in fixture["records"]:
            assert person["full_name"].lower() not in r.prompt.lower()
            assert person["email"] not in r.prompt
            assert not person["phone"] or person["phone"] not in r.prompt
        assert "@" not in r.prompt


# --- discovery and validation --------------------------------------------------------------------
def test_free_mail_mobile_and_off_domain_are_blocked():
    cfg = get_account_cfg().contacts
    c = discover.Candidate("A Person", "CFO", "GB", email="a.person@gmail.com",
                           phone="+44 7700 900123", phone_type="mobile")
    reasons = {r.reason for r in discover.validate(c, "acme.example", cfg)}
    assert reasons == {"personal_email", "private_phone"} and c.email is None and c.phone is None
    c2 = discover.Candidate("B Person", "CTO", "GB", email="b@other-company.example")
    assert [r.reason for r in discover.validate(c2, "acme.example", cfg)] == ["non_company_email"]
    c3 = discover.Candidate("C Person", "CTO", "GB", email="C.Person@Acme.example", phone="+44 20 7946 0000",
                            phone_type="office")
    assert discover.validate(c3, "acme.example", cfg) == [] and c3.email == "c.person@acme.example"


def test_leadership_pages_and_licensed_records_merge(run):
    out, _, _ = run("brightforge")
    graham = next(c for c in out.contacts.contacts if c.full_name == "Graham Ellis")
    assert [s.source_code for s in graham.sources] == ["company_website"]
    eleanor = next(c for c in out.contacts.contacts if c.full_name == "Eleanor Whitcombe")
    assert {s.source_code for s in eleanor.sources} == {"licensed_contact_api", "company_website"}
    blocked = {(b.full_name, b.reason) for b in out.contacts.blocked}
    assert {("Daniel Okafor", "personal_email"), ("Daniel Okafor", "private_phone")} <= blocked
    daniel = next(c for c in out.contacts.contacts if c.full_name == "Daniel Okafor")
    assert daniel.business_email_masked is None and daniel.phone_masked is None and not daniel.contactable


def test_honorifics_are_merged():
    assert discover.name_key("Dr. Layla Haddad") == discover.name_key("Layla Haddad")


# --- verification ---------------------------------------------------------------------------------
def test_verification_statuses_and_flaky_provider_retry(run):
    out, reg, _ = run("merlion")
    nur = next(c for c in out.contacts.contacts if c.full_name == "Nur Aisyah")
    assert nur.email_status == "verified"                      # failed once (503), retried
    provider_calls = [c for c in reg.calls if c.name == "email-verification-provider"]
    assert any(not c.ok and "503" in c.error for c in provider_calls)
    kaveri, _, _ = run("kaveri")
    status = {c.full_name: c.email_status for c in kaveri.contacts.contacts}
    assert status["Rohit Bansal"] == "invalid" and status["Arvind Subramaniam"] == "verified"
    bright, _, _ = run("brightforge")
    assert {c.full_name: c.email_status for c in bright.contacts.contacts}["Hannah Pryce"] == "risky"


def test_mx_lookup_is_once_per_domain_and_verifications_are_cached(run):
    _, reg, _ = run("brightforge")
    assert sum(c.name == "email-dns-check" for c in reg.calls) == 1
    out2, reg2, _ = run("brightforge")
    assert not any(c.name in ("email-dns-check", "email-verification-provider") for c in reg2.calls)
    assert any(v.method == "cache" for v in out2.contacts.verifications)


def test_domain_without_mx_is_invalid():
    from app.account.contacts.verify import verify
    from app.account.orchestrator import get_store
    from app.account.permissions import ScopedStore, ScopedTools
    from app.config import get_spec
    from app.tools import get_registry

    cfg = get_account_cfg()
    tools = ScopedTools(get_registry(get_spec()), "contacts", cfg.tracks["contacts"])
    store = ScopedStore(get_store(), "sandbox-tenant", "contacts", cfg.tracks["contacts"])
    status, steps = verify("x@no-mail-domain.example", "h1", tools, store, 30, {})
    assert status == "invalid" and steps[-1].method == "mx"
    status, _ = verify("not-an-email", "h2", tools, store, 30, {})
    assert status == "invalid"


# --- jurisdiction + contactable ---------------------------------------------------------------------
LIA_GB = TenantPolicy(legitimate_interest_assessments=["GB"])
NO_LIA = TenantPolicy()


@pytest.mark.parametrize("country,tenant,consent,allowed,basis", [
    ("GB", LIA_GB, "none", True, "legitimate_interest"),
    ("GB", NO_LIA, "none", False, None),
    ("FR", LIA_GB, "none", False, None),
    ("DE", LIA_GB, "none", False, None),
    ("DE", LIA_GB, "granted", True, "consent"),
    ("IN", NO_LIA, "granted", True, "consent"),
    ("IN", NO_LIA, "none", False, None),
    ("SG", NO_LIA, "none", True, "business_contact"),
    ("AE", NO_LIA, "none", False, None),
    ("US", NO_LIA, "none", True, "opt_out_model"),
    ("CA", NO_LIA, "none", False, None),
    ("ZZ", NO_LIA, "none", False, None),
    ("SG", NO_LIA, "opted_out", False, None),
])
def test_jurisdiction_rules(country, tenant, consent, allowed, basis):
    d = jurisdiction.decide(country, "email", tenant, consent)
    assert (d.allowed, d.basis) == (allowed, basis), d.reason


def test_canada_conspicuous_publication():
    assert jurisdiction.decide("CA", "email", NO_LIA, "none", published_on_company_site=True).allowed


def test_contactable_is_pure_and_explains_itself():
    yes = Decision(True, "consent", "law", "recorded consent")
    no = Decision(False, None, "law", "needs consent")
    assert contactable(True, "verified", False, "granted", yes) == (True, ["lawful basis: recorded consent"])
    ok, reasons = contactable(True, "risky", True, "opted_out", no)
    assert not ok and [r.split(":")[0] for r in reasons] == ["unverified_email", "suppressed", "opted_out",
                                                             "jurisdiction"]
    assert contactable(False, "none", False, "none", yes)[1][0].startswith("no_business_email")


def test_contactability_in_the_golden_set(run):
    expect = {
        "brightforge": {"Eleanor Whitcombe": True, "Tomasz Nowak": True, "Hannah Pryce": False,
                        "Klaus Brenner": False},
        "northwind": {"Aisha Rahman": True, "Camille Laurent": False, "Oliver Grant": False},
        "kaveri": {"Arvind Subramaniam": True, "Sneha Iyer": True, "Meera Krishnan": False},
        "sahyadri": {"Vikram Deshpande": True, "Anjali Kulkarni": False},
        "merlion": {"Tan Wei Ming": True, "Jason Lim": False},
        "dune": {"Layla Haddad": True, "Omar Farouk": False},
    }
    for key, people in expect.items():
        out, _, _ = run(key)
        got = {c.full_name: c.contactable for c in out.contacts.contacts}
        for name, value in people.items():
            assert got[name] is value, (key, name)


def test_tenant_without_lia_gets_no_gb_contacts(run):
    out, _, _ = run("brightforge", tenant="tenant-b")
    assert not any(c.contactable for c in out.contacts.contacts if c.jurisdiction == "GB")


# --- consent, suppression, opt-out --------------------------------------------------------------------
def test_consent_records_are_append_only(run):
    from app.account.orchestrator import get_store

    run("kaveri")
    store = get_store()
    assert store.select("consent_records", "sandbox-tenant")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("UPDATE consent_records SET status = 'granted'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        store.conn.execute("DELETE FROM consent_records")


def test_opt_out_cancels_scheduled_messages_immediately_and_blocks_the_contact(run):
    from app.account.orchestrator import get_store

    first, _, _ = run("merlion")
    tan = next(c for c in first.contacts.contacts if c.full_name == "Tan Wei Ming")
    assert tan.contactable
    store = get_store()
    m1 = platform.schedule_message(store, "sandbox-tenant", tan.email_hash, "2027-01-05T09:00:00Z")
    m2 = platform.schedule_message(store, "sandbox-tenant", tan.email_hash, "2027-01-12T09:00:00Z")
    assert platform.opt_out(store, "sandbox-tenant", "weiming.tan@merlionfreight.example",
                            "Unsubscribe link") == 2
    msgs = {m["id"]: m["status"] for m in store.select("scheduled_messages", "sandbox-tenant")}
    assert msgs == {m1: "cancelled", m2: "cancelled"}
    with pytest.raises(PermissionError):
        platform.schedule_message(store, "sandbox-tenant", tan.email_hash, "2027-02-01T09:00:00Z")
    second, _, _ = run("merlion")
    tan2 = next(c for c in second.contacts.contacts if c.full_name == "Tan Wei Ming")
    assert not tan2.contactable and tan2.consent_status == "opted_out"
    assert any(b.full_name == "Tan Wei Ming" and b.reason == "opted_out" for b in second.contacts.blocked)


def test_suppression_service_failure_fails_closed(run, monkeypatch):
    from app.tools import mocks

    def down(**_):
        raise RuntimeError("suppression service unavailable (503)")
    monkeypatch.setitem(mocks.MOCK_TOOLS, "suppression-service", down)
    out, _, _ = run("dune")
    assert out.contacts.status == "completed"
    assert not any(c.contactable for c in out.contacts.contacts)


# --- encryption, hashing, logs ---------------------------------------------------------------------
def test_contact_data_is_encrypted_at_rest(run):
    from app.account.orchestrator import get_store

    out, _, _ = run("brightforge")
    store = get_store()
    dump = "\n".join(store.conn.iterdump())
    for email in ("e.whitcombe@brightforge-precision.example", "t.nowak@brightforge-precision.example"):
        assert email not in dump
    assert "7946 0101" not in dump
    row = store.select("contacts", "sandbox-tenant", {"full_name": "Eleanor Whitcombe"})[0]
    assert crypto.decrypt(row["email_encrypted"]) == "e.whitcombe@brightforge-precision.example"
    assert row["email_hash"] == crypto.email_hash(" E.Whitcombe@Brightforge-Precision.example ")
    assert row["email_masked"] == "e***@brightforge-precision.example"
    raw = json.dumps(out.model_dump(mode="json"))
    assert "e.whitcombe@" not in raw


def test_logs_are_redacted(caplog):
    assert redact("mail a.b@acme.example or call +44 20 7946 0101") == "mail [EMAIL] or call [PHONE]"
    logger = logging.getLogger("a2.test")
    handler_records = []

    class H(logging.Handler):
        def emit(self, record):
            handler_records.append(self.format(record))
    h = H()
    h.addFilter(RedactingFilter())
    logger.addHandler(h)
    logger.warning("contact %s at %s", "x.y@acme.example", "+65 6000 1001")
    logger.removeHandler(h)
    assert handler_records == ["contact [EMAIL] at [PHONE]"]


def test_live_mode_requires_real_keys(monkeypatch):
    from app import config
    from app.account import settings

    monkeypatch.delenv("CONTACTS_ENCRYPTION_KEY")
    monkeypatch.setenv("AGENT_MODE", "live")
    config.get_settings.cache_clear()
    settings.get_account_env.cache_clear()
    settings.get_keys.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="must be set in live mode"):
            settings.get_keys()
    finally:
        config.get_settings.cache_clear()
