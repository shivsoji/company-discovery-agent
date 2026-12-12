"""14-attribute company profile (§4.7). Every attribute carries sources[] and
citations[]; anything derived rather than read is marked inferred=True.
A1 facts are AUTHORITATIVE: year, industry, size and revenue come from them,
never from page text, so a web page cannot contradict the registry."""
from __future__ import annotations

from ...account.company_directory import Company, Fact, industry_label
from ..schemas import CompanyProfile, ProfileAttribute
from . import extract
from .index import Chunk, HybridIndex

COUNTRY = {"GB": "United Kingdom", "IN": "India", "SG": "Singapore", "AE": "United Arab Emirates",
           "US": "United States", "DE": "Germany", "FR": "France", "CA": "Canada"}


def _attr(value, chunks: list[Chunk] = (), facts: list[Fact] = (), inferred: bool = False):
    return ProfileAttribute(
        value=value,
        sources=sorted({c.url for c in chunks} | {f.source_url for f in facts}),
        citations=[c.id for c in chunks] + [f.id for f in facts],
        inferred=inferred,
    )


def _first(pairs, n=1):
    seen, out = set(), []
    for s, c in pairs:
        if s not in seen:
            seen.add(s)
            out.append((s, c))
        if len(out) >= n:
            break
    return out


def _join(pairs) -> str | None:
    return " ".join(s for s, _ in pairs) or None


def build_profile(company: Company, chunks: list[Chunk], index: HybridIndex,
                  signals: list, year: int) -> CompanyProfile:
    facts = {f.field: f for f in company.facts}
    fv = lambda k: facts[k].value if k in facts else None  # noqa: E731
    ff = lambda *ks: [facts[k] for k in ks if k in facts]  # noqa: E731

    about = [c for c in chunks if "/about" in c.url]
    overview = _first([(c.text.split(". ")[0].rstrip(".") + ".", c) for c in about])
    products = _first(extract.sentences_with([c for c, _ in index.search("products services offerings", 6)],
                                             "products"), 2)
    model = _first(extract.sentences_with(chunks, "business_model"))
    geo = _first(extract.sentences_with(chunks, "geography"), 2)
    employees = _first(extract.sentences_with(chunks, "employees"))
    news = sorted([c for c in chunks if c.published_at and "/news/" in c.url],
                  key=lambda c: c.published_at, reverse=True)
    seen_urls, dev_chunks = set(), []
    for c in news:
        if c.url not in seen_urls:
            seen_urls.add(c.url)
            dev_chunks.append(c)
    expansion = _first(extract.sentences_with(news, "expansion"), 2)
    tech = extract.tech_mentions(chunks)
    if not tech:                    # no named vendor: fall back to the first sentence about systems
        tech = _first([(s, c) for c in chunks for s in [x for x in c.text.split(". ")
                                                        if extract.TECH_WORDS.search(x)]])
    challenges = _first(extract.sentences_with(chunks, "challenge"), 2)
    investments = _first(extract.sentences_with(chunks, "investment"), 2)

    dx, dx_chunks = [], []
    for name, age, c in extract.erp_age(chunks, year):
        if age >= 10:
            dx.append(f"replace the {age}-year-old {name} ERP")
            dx_chunks.append(c)
    for s, c in extract.sentences_with(chunks, "challenge"):
        low = s.lower()
        if "spreadsheet" in low or "manual" in low:
            dx.append("digitise manual records and document handling")
            dx_chunks.append(c)
            break
    for s, c in extract.sentences_with(chunks, "challenge"):
        if any(w in s.lower() for w in ("labour", "attrition", "recruiting", "shortage")):
            dx.append("workforce planning and HR systems")
            dx_chunks.append(c)
            break

    city, country = fv("city"), fv("country")
    location = ", ".join(x for x in (city, COUNTRY.get(country or "", country)) if x)
    return CompanyProfile(
        overview=_attr(_join(overview), [c for _, c in overview]),
        year_established=_attr(fv("founded_year"), facts=ff("founded_year")),
        industry=_attr(industry_label(fv("industry_id")), facts=ff("industry_id")),
        business_model=_attr(_join(model), [c for _, c in model]),
        products=_attr(_join(products), [c for _, c in products]),
        geography=_attr("; ".join(x for x in [location, _join(geo)] if x) or None,
                        [c for _, c in geo], ff("city", "country")),
        employees=_attr(fv("employee_band"), [c for _, c in employees], ff("employee_band")),
        revenue_band=_attr(fv("revenue_band"), facts=ff("revenue_band")),
        developments=_attr("; ".join(c.title or c.text for c in dev_chunks[:4]) or None, dev_chunks[:4]),
        expansion=_attr(_join(expansion), [c for _, c in expansion]),
        technology_ecosystem=_attr(", ".join(n for n, _ in tech) or None, [c for _, c in tech]),
        challenges=_attr(_join(challenges), [c for _, c in challenges]),
        dx_opportunities=_attr(("Inferred: " + "; ".join(dict.fromkeys(dx)) + ".") if dx else None,
                               list(dict.fromkeys(dx_chunks)), inferred=True),
        potential_investments=_attr(_join(investments), [c for _, c in investments]),
    )
