"""Rule-based extraction shared by the profile, the report and the signals.

Everything here is deterministic and explainable: patterns over cited chunks.
Live mode adds model-written prose on top, but facts still come from here or A1.
"""
from __future__ import annotations

import re

from ..crawl import split_sentences
from .index import Chunk

TECH_VENDORS = [
    "SAP ECC", "SAP S/4HANA", "SAP", "Oracle E-Business Suite", "Oracle Retail", "Oracle",
    "Microsoft Azure", "Azure", "AWS", "Google Cloud", "Databricks", "Snowflake", "Salesforce",
    "ServiceNow", "Workday", "Zoho People", "Zoho", "Tally", "Xero", "CargoWise", "Blue Yonder",
    "Spark", "Kubernetes", "Microsoft Dynamics",
]
ERP_NAMES = ["SAP ECC", "SAP S/4HANA", "Oracle E-Business Suite", "Microsoft Dynamics", "Tally"]

PATTERNS = {
    "challenge": re.compile(r"\b(challenge|pressure|shortage|bottleneck|risk|squeez|attrition|constraint|"
                            r"still kept in spreadsheets|manual|concentration)", re.I),
    "investment": re.compile(r"\b(plans? to (invest|open|automate|replace)|will invest|invest(ing)? in|"
                             r"over the next|by 20\d\d)", re.I),
    "business_model": re.compile(r"\b(subscription|priced|billed|build-to-print|per part|"
                                 r"recurring|managed-services|contracts with)\b", re.I),
    "products": re.compile(r"\b(products? include|services include|core services|offers?|manufactur|"
                           r"builds|provides|supplies)\b", re.I),
    "geography": re.compile(r"\b(headquartered|based|plants? in|offices? in|exports?|across|in (the )?"
                            r"(United Kingdom|India|Germany|France|Singapore|Dubai|Gulf|Middle East|"
                            r"Southeast Asia|Lisbon|London))\b", re.I),
    "employees": re.compile(r"\b(employs?|employees|headcount|staff)\b", re.I),
    "expansion": re.compile(r"\b(opened|opening|opens|expan|new (office|plant|hall|clinic|line)|"
                            r"adds? capacity|build a production line)", re.I),
    "hiring": re.compile(r"\b(hiring|recruiting|recruit)\b", re.I),
    "tech_adoption": re.compile(r"\b(migrated|implemented|launched|adopt|partner|SOC 2|platform)\b", re.I),
    "leadership": re.compile(r"\b(appointed|appoints|joined .* as|named .* as)\b", re.I),
}
TECH_WORDS = re.compile(r"\b(ERP|software|system|systems|cloud|platform|app|portal|electronic medical "
                        r"record|machine monitoring|data programme|automation|API|APIs)\b")
YEAR_FOUNDED = re.compile(r"\b[Ff]ounded(?: in [A-Z][a-z]+)? in (\d{4})|\b[Ff]ounded in (\d{4})")
IMPLEMENTED_IN = re.compile(r"implemented in (\d{4})")


def sentences_with(chunks: list[Chunk], key: str) -> list[tuple[str, Chunk]]:
    pat = PATTERNS[key]
    out = []
    for c in chunks:
        for s in split_sentences(c.text):
            if pat.search(s):
                out.append((s, c))
    return out


def tech_mentions(chunks: list[Chunk]) -> list[tuple[str, Chunk]]:
    found: dict[str, Chunk] = {}
    for c in chunks:
        for vendor in TECH_VENDORS:
            if re.search(r"(?<![\w/])" + re.escape(vendor) + r"(?![\w/])", c.text):
                if not any(vendor in v and vendor != v for v in found) and vendor not in found:
                    found[vendor] = c
    # keep the most specific name (SAP ECC over SAP)
    names = sorted(found, key=len, reverse=True)
    keep = [n for n in names if not any(n != o and n in o for o in names)]
    return [(n, found[n]) for n in sorted(keep, key=lambda n: found[n].id)]


def erp_age(chunks: list[Chunk], year: int) -> list[tuple[str, int, Chunk]]:
    out = []
    for c in chunks:
        for s in split_sentences(c.text):
            m = IMPLEMENTED_IN.search(s)
            if m and any(e in s for e in ERP_NAMES):
                name = next(e for e in ERP_NAMES if e in s)
                out.append((name, year - int(m.group(1)), c))
    return out
