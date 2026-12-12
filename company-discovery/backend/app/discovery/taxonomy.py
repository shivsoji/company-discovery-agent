"""Reference data: countries, cities, industries, size bands.

Kept in code (not YAML) because it is versioned with the normaliser and the
parser that depend on it. Add a value here, then add a test.
"""
from __future__ import annotations

import re

# --- Countries (ISO 3166-1 alpha-2) ------------------------------------------
COUNTRY_ALIASES: dict[str, str] = {
    "gb": "GB", "uk": "GB", "u.k.": "GB", "united kingdom": "GB", "great britain": "GB",
    "britain": "GB", "england": "GB", "scotland": "GB", "wales": "GB",
    "in": "IN", "india": "IN", "bharat": "IN",
    "sg": "SG", "singapore": "SG",
    "ae": "AE", "uae": "AE", "u.a.e.": "AE", "united arab emirates": "AE", "emirates": "AE",
    "us": "US", "usa": "US", "u.s.": "US", "united states": "US", "america": "US",
    "de": "DE", "germany": "DE",
    "au": "AU", "australia": "AU",
}

COUNTRY_NAMES: dict[str, str] = {
    "GB": "United Kingdom", "IN": "India", "SG": "Singapore", "AE": "United Arab Emirates",
    "US": "United States", "DE": "Germany", "AU": "Australia",
}

# City -> (canonical name, country). Aliases map old/alternate names.
CITIES: dict[str, tuple[str, str]] = {
    "london": ("London", "GB"), "manchester": ("Manchester", "GB"),
    "birmingham": ("Birmingham", "GB"), "leeds": ("Leeds", "GB"), "bristol": ("Bristol", "GB"),
    "cambridge": ("Cambridge", "GB"), "sheffield": ("Sheffield", "GB"),
    "southampton": ("Southampton", "GB"), "leicester": ("Leicester", "GB"),
    "glasgow": ("Glasgow", "GB"), "edinburgh": ("Edinburgh", "GB"),
    "mumbai": ("Mumbai", "IN"), "bombay": ("Mumbai", "IN"),
    "bengaluru": ("Bengaluru", "IN"), "bangalore": ("Bengaluru", "IN"),
    "chennai": ("Chennai", "IN"), "madras": ("Chennai", "IN"), "pune": ("Pune", "IN"),
    "hyderabad": ("Hyderabad", "IN"), "delhi": ("Delhi", "IN"), "new delhi": ("Delhi", "IN"),
    "gurugram": ("Gurugram", "IN"), "gurgaon": ("Gurugram", "IN"), "kochi": ("Kochi", "IN"),
    "cochin": ("Kochi", "IN"), "coimbatore": ("Coimbatore", "IN"),
    "ahmedabad": ("Ahmedabad", "IN"), "jaipur": ("Jaipur", "IN"),
    "dubai": ("Dubai", "AE"), "abu dhabi": ("Abu Dhabi", "AE"), "sharjah": ("Sharjah", "AE"),
}

# --- Industries ---------------------------------------------------------------
# id -> label, free-text aliases, UK SIC 2007 mapping.
#   sic_exact:   5-digit codes that pin the industry (checked first)
#   sic_divisions: 2-digit divisions
#   ch_query_codes: codes sent to Companies House advanced search (exact-match filter)
INDUSTRIES: dict[str, dict] = {
    "manufacturing": {
        "label": "Manufacturing",
        "aliases": ["manufacturing", "manufacturer", "manufacturers", "industrial", "factory",
                    "engineering", "fabrication", "precision engineering", "textiles", "food processing"],
        "sic_divisions": [str(d) for d in range(10, 34)],
        "sic_exact": [],
        "ch_query_codes": ["10890", "13990", "22290", "24100", "25110", "25620", "25990",
                           "28290", "28990", "29320", "32500", "33120"],
    },
    "software": {
        "label": "Software",
        "aliases": ["software", "saas", "product company", "software products"],
        "sic_divisions": ["58"],
        "sic_exact": ["62011", "62012", "58290", "58210"],
        "ch_query_codes": ["62011", "62012", "58290"],
    },
    "it_services": {
        "label": "IT services",
        "aliases": ["it services", "it service", "it consulting", "technology services",
                    "managed services", "it outsourcing"],
        "sic_divisions": ["62", "63"],
        "sic_exact": ["62020", "62030", "62090", "63110"],
        "ch_query_codes": ["62020", "62030", "62090", "63110"],
    },
    "logistics": {
        "label": "Logistics",
        "aliases": ["logistics", "freight", "shipping", "transport", "transportation",
                    "warehousing", "supply chain", "cold chain"],
        "sic_divisions": ["49", "50", "51", "52", "53"],
        "sic_exact": [],
        "ch_query_codes": ["49410", "52101", "52103", "52290", "53202"],
    },
    "healthcare": {
        "label": "Healthcare",
        "aliases": ["healthcare", "health care", "health", "medical", "hospital", "hospitals",
                    "clinic", "clinics", "pharma", "pharmaceutical", "pharmaceuticals", "medtech"],
        "sic_divisions": ["86", "87", "21"],
        "sic_exact": ["32500"],
        "ch_query_codes": ["86101", "86210", "86900", "21100", "21200", "32500"],
    },
    "financial_services": {
        "label": "Financial services",
        "aliases": ["financial services", "finance", "fintech", "banking", "insurance",
                    "payments", "lending"],
        "sic_divisions": ["64", "65", "66"],
        "sic_exact": [],
        "ch_query_codes": ["64191", "64999", "66190", "66220"],
    },
    "retail": {
        "label": "Retail",
        "aliases": ["retail", "retailer", "retailers", "e-commerce", "ecommerce", "trading",
                    "consumer goods"],
        "sic_divisions": ["47"],
        "sic_exact": [],
        "ch_query_codes": ["47190", "47910", "47710"],
    },
    "mining": {
        "label": "Mining",
        "aliases": ["mining", "quarrying", "minerals"],
        "sic_divisions": ["05", "06", "07", "08", "09"],
        "sic_exact": [],
        "ch_query_codes": ["07290", "08990"],
    },
}

# --- Size bands -----------------------------------------------------------------
EMPLOYEE_BANDS: list[tuple[str, int, int | None]] = [
    ("1-10", 1, 10), ("11-50", 11, 50), ("51-200", 51, 200), ("201-500", 201, 500),
    ("501-1000", 501, 1000), ("1001-5000", 1001, 5000), ("5001+", 5001, None),
]
# USD annual revenue, millions.
REVENUE_BANDS: list[tuple[str, float, float | None]] = [
    ("<1M", 0, 1), ("1M-10M", 1, 10), ("10M-50M", 10, 50), ("50M-250M", 50, 250),
    ("250M+", 250, None),
]
EMPLOYEE_BAND_IDS = [b[0] for b in EMPLOYEE_BANDS]
REVENUE_BAND_IDS = [b[0] for b in REVENUE_BANDS]


def country_iso(value: str | None) -> str | None:
    if not value:
        return None
    key = value.strip().lower()
    if len(key) == 2 and key.upper() in COUNTRY_NAMES:
        return key.upper()
    return COUNTRY_ALIASES.get(key)


def canonical_city(value: str | None) -> tuple[str, str | None] | None:
    """Returns (canonical city, its country or None when the city is unknown)."""
    if not value or not value.strip():
        return None
    key = re.sub(r"\s+", " ", value.strip().lower())
    if key in CITIES:
        return CITIES[key]
    return (" ".join(w.capitalize() for w in key.split()), None)


def industry_id(value: str | None) -> str | None:
    """Free text or an id -> industry id. None when unknown (never guessed)."""
    if not value:
        return None
    key = value.strip().lower().replace("-", " ").replace("_", " ")
    if key.replace(" ", "_") in INDUSTRIES:
        return key.replace(" ", "_")
    for ind_id, ind in INDUSTRIES.items():
        if key in ind["aliases"]:
            return ind_id
    return None


def industry_from_sic(codes: list[str] | None) -> str | None:
    """UK SIC 2007 codes -> industry id. Exact 5-digit codes win over divisions."""
    if not codes:
        return None
    for code in codes:
        for ind_id, ind in INDUSTRIES.items():
            if code in ind["sic_exact"]:
                return ind_id
    for code in codes:
        division = code[:2]
        for ind_id, ind in INDUSTRIES.items():
            if division in ind["sic_divisions"]:
                return ind_id
    return None


def employee_band(value: str | int | None) -> str | None:
    """'201-500', '200 to 500', 350 -> a band id. Unparseable -> None."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if text in EMPLOYEE_BAND_IDS:
            return text
        nums = [int(n) for n in re.findall(r"\d+", text)]
        if not nums:
            return None
        count = (nums[0] + nums[1]) // 2 if len(nums) >= 2 else nums[0]
    else:
        count = int(value)
    for band, low, high in EMPLOYEE_BANDS:
        if count >= low and (high is None or count <= high):
            return band
    return None


def revenue_band(value: str | float | None) -> str | None:
    """'10M-50M' or a USD-millions number -> a band id."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        text = value.strip().upper().replace(" ", "")
        if text in REVENUE_BAND_IDS:
            return text
        nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
        if not nums:
            return None
        amount = nums[0]
    else:
        amount = float(value)
    for band, low, high in REVENUE_BANDS:
        if amount >= low and (high is None or amount < high):
            return band
    return None
