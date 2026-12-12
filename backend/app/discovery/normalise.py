"""Normalise before you dedupe (§3.7).

Turns a connector's RawRecord into a NormRecord with clean, comparable
values. Anything that cannot be parsed is dropped, never guessed.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from . import taxonomy
from .schemas import RawRecord
from .settings import SourceCfg

# Fields a company row carries (and that provenance must cover).
COMPANY_FIELDS = (
    "name", "domain", "website", "country", "city", "industry_id",
    "founded_year", "employee_band", "revenue_band", "registry_id",
)

# Legal-form tokens stripped from the END of a name key (and "the" from the start).
_LEGAL_SUFFIXES = {
    "ltd", "limited", "pvt", "private", "plc", "llp", "llc", "inc", "incorporated",
    "corp", "corporation", "co", "company", "pte", "fze", "fzco", "fz", "gmbh", "sa",
    "bv", "ag", "pty", "group", "holdings",
}
_DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def clean_domain(value: str | None) -> str | None:
    """'HTTPS://www.Example.co.uk/about?x=1' -> 'example.co.uk'. Invalid -> None."""
    if not value or not str(value).strip():
        return None
    text = str(value).strip().lower()
    if "://" not in text:
        text = "http://" + text
    host = urlsplit(text).hostname or ""
    host = host.rstrip(".")
    host = host.removeprefix("www.")
    return host if _DOMAIN_RE.match(host) else None


# Kept upper-case when title-casing an ALL-CAPS registry name.
_ACRONYMS = {"IT", "PLC", "LLP", "LLC", "FZE", "FZCO", "FZ", "UK", "AI", "HR", "BPO", "GMBH", "UAE"}


def _title(text: str) -> str:
    def word(w: str) -> str:
        core = w.strip(".,()&")
        if core.upper() in _ACRONYMS:
            return w.upper()
        return "-".join(p[:1].upper() + p[1:].lower() for p in w.split("-"))

    return " ".join(word(w) for w in text.split(" "))


def clean_name(value: str | None) -> str | None:
    """Display form: trimmed, single-spaced, Unicode-normalised; ALL-CAPS
    registry names are title-cased (the comparison key is unaffected)."""
    if not value:
        return None
    text = unicodedata.normalize("NFKC", str(value))
    text = re.sub(r"\s+", " ", text).strip(" ,.;")
    letters = [c for c in text if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        text = _title(text)
    return text or None


def name_key(value: str | None) -> str:
    """Comparison form: lowercase ASCII, '&'->'and', no punctuation, no legal suffix."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    tokens = text.split()
    if tokens and tokens[0] == "the":
        tokens = tokens[1:]
    while len(tokens) > 1 and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def _year(value: object) -> int | None:
    if value is None or value == "":
        return None
    match = re.search(r"\b(1[89]\d{2}|20\d{2})\b", str(value))
    return int(match.group(1)) if match else None


@dataclass
class NormRecord:
    source_code: str
    source_type: str
    reliability: float
    source_ref: str
    source_url: str
    collected_at: datetime
    synthetic: bool
    values: dict[str, object] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return name_key(str(self.values.get("name", "")))

    @property
    def domain(self) -> str | None:
        return self.values.get("domain")  # type: ignore[return-value]

    @property
    def country(self) -> str:
        return str(self.values.get("country", ""))


def normalise(raw: RawRecord, source: SourceCfg) -> NormRecord | None:
    """Returns None when the record lacks a usable name or country."""
    f = raw.fields
    values: dict[str, object] = {}

    name = clean_name(f.get("name"))
    country = taxonomy.country_iso(f.get("country"))
    if not name or not country:
        return None
    values["name"] = name
    values["country"] = country

    domain = clean_domain(f.get("domain")) or clean_domain(f.get("website"))
    if domain:
        values["domain"] = domain
        values["website"] = f"https://{domain}/"

    city = taxonomy.canonical_city(f.get("city"))
    if city:
        values["city"] = city[0]

    ind = taxonomy.industry_id(f.get("industry")) or taxonomy.industry_from_sic(f.get("sic_codes"))
    if ind:
        values["industry_id"] = ind

    year = _year(f.get("founded_year") or f.get("date_of_creation"))
    if year:
        values["founded_year"] = year

    band = taxonomy.employee_band(f.get("employee_band") or f.get("employees"))
    if band:
        values["employee_band"] = band

    rev = taxonomy.revenue_band(f.get("revenue_band"))
    if rev:
        values["revenue_band"] = rev

    if f.get("registry_id"):
        values["registry_id"] = str(f["registry_id"]).strip().upper()

    return NormRecord(
        source_code=raw.source_code,
        source_type=source.source_type,
        reliability=source.reliability,
        source_ref=raw.source_ref,
        source_url=raw.source_url,
        collected_at=raw.collected_at,
        synthetic=raw.synthetic,
        values=values,
    )
