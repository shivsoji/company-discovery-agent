"""Contact discovery from AUTHORISED sources only (§4.6).

  licensed_contact_api   the licensed provider (sandbox fixture through the mock tool)
  company_website        leadership/team pages of the SHARED crawl (names + titles only)
Forbidden sources (LinkedIn, Sales Navigator, scrapers) are refused at input validation.

Then validation, before anything is stored:
  free-mail address (gmail, yahoo, ...)  -> email dropped, blocked[personal_email]
  address not on the company's domain    -> email dropped, blocked[non_company_email]
  mobile number                          -> phone dropped, blocked[private_phone]
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from ..crawl import Page
from ..permissions import ScopedTools, TransientToolError
from ..settings import ContactsCfg

_LINE = re.compile(r"^\s*(?P<name>[A-Z][\w.' -]+?)\s+[—–-]\s+(?P<title>.+?)\s*$")
_HONORIFIC = re.compile(r"^(dr|mr|mrs|ms|prof)\.?\s+", re.IGNORECASE)
_EMAIL_SYNTAX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


@dataclass
class Candidate:
    full_name: str
    title: str
    country: str | None
    email: str | None = None
    phone: str | None = None
    phone_type: str | None = None
    sources: list[dict] = field(default_factory=list)


@dataclass
class Rejection:
    full_name: str
    title: str
    reason: str
    detail: str


def name_key(name: str) -> str:
    return " ".join(re.findall(r"[a-z]+", _HONORIFIC.sub("", name.strip()).lower()))


def clean_name(name: str) -> str:
    return _HONORIFIC.sub("", name.strip())


def from_leadership_pages(pages: list[Page]) -> list[Candidate]:
    out = []
    for page in pages:
        if not re.search(r"/(leadership|team|management|board)", page.url):
            continue
        for line in page.text.split("\n\n"):
            m = _LINE.match(line)
            if m:
                out.append(Candidate(
                    full_name=clean_name(m["name"]), title=m["title"], country=None,
                    sources=[{"source_code": "company_website", "source_ref": page.url,
                              "source_url": page.url,
                              "collected_at": datetime.now(UTC).isoformat()}]))
    return out


def from_licensed_api(tools: ScopedTools, domain: str) -> list[Candidate]:
    call = tools.call_with_retry("licensed-contact-api", domain=domain)
    if not call.ok:
        raise TransientToolError(f"licensed contact API failed: {call.error}")
    out = []
    for r in (call.result or {}).get("records", []):
        out.append(Candidate(
            full_name=clean_name(r["full_name"]), title=r["title"], country=r.get("country"),
            email=r.get("email"), phone=r.get("phone"), phone_type=r.get("phone_type"),
            sources=[{"source_code": "licensed_contact_api", "source_ref": r["provider_ref"],
                      "source_url": f"https://api.licensed-contacts.sandbox.example/v1/people/{r['provider_ref']}",
                      "collected_at": r.get("as_of") or datetime.now(UTC).isoformat()}]))
    return out


def merge(cands: list[Candidate]) -> list[Candidate]:
    """Same person from two sources -> one candidate with both sources.
    The licensed record wins for contact fields; the website confirms the title."""
    by_key: dict[str, Candidate] = {}
    for c in cands:
        key = name_key(c.full_name)
        if key not in by_key:
            by_key[key] = c
            continue
        cur = by_key[key]
        cur.sources += c.sources
        cur.email = cur.email or c.email
        cur.phone, cur.phone_type = cur.phone or c.phone, cur.phone_type or c.phone_type
        cur.country = cur.country or c.country
    return list(by_key.values())


def validate(c: Candidate, company_domain: str | None, cfg: ContactsCfg) -> list[Rejection]:
    """Mutates the candidate (drops personal data) and returns what was blocked."""
    blocked = []
    if c.email:
        email = c.email.strip().lower()
        domain = email.split("@")[-1]
        if not _EMAIL_SYNTAX.match(email):
            blocked.append(Rejection(c.full_name, c.title, "unverified_email", "email fails syntax check"))
            c.email = None
        elif domain in cfg.personal_email_domains:
            blocked.append(Rejection(c.full_name, c.title, "personal_email",
                                     f"free-mail address ({domain}) is personal, not business"))
            c.email = None
        elif company_domain and not (domain == company_domain or domain.endswith("." + company_domain)):
            blocked.append(Rejection(c.full_name, c.title, "non_company_email",
                                     f"address is not on the company domain {company_domain}"))
            c.email = None
        else:
            c.email = email
    if c.phone and (c.phone_type or "").lower() in ("mobile", "personal", "home"):
        blocked.append(Rejection(c.full_name, c.title, "private_phone",
                                 "mobile/personal numbers are not collected"))
        c.phone, c.phone_type = None, None
    return blocked
