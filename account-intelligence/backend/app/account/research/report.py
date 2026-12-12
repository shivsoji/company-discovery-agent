"""The 8-section intelligence report (FSD Module 2).

Every factual sentence ends with [c:<id>] before its full stop; ids are chunk ids
(w3.1), A1 fact ids (f.founded_year) or Track B contact-source ids (cs.2). A
sentence without a citation must start with "Inferred:".

offline-extractive  sentences are selected from the sources (deterministic, supported
                    by construction); used in CI, tests and evals
live-llm            the §4.8 prompt (prompts/v1.md) drafts each section from the same
                    retrieved chunks and facts; the eval gate then checks it
Sections 7 (decision-makers) and 8 (engagement) are written at the JOIN, after Track B.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..company_directory import _SUFFIX, Company, industry_label
from ..crawl import split_sentences
from ..llm_gateway import LLMGateway, parse_json
from ..schemas import CompanyProfile, ReportSection, Signal
from ..settings import DepthCfg, SectionCfg
from . import extract
from .index import Chunk, HybridIndex

PROMPTS = Path(__file__).parent / "prompts"
FACT_SENTENCES = {
    "founded_year": "{name} was founded in {v}.",
    "city": "{name} is based in {v}.",
    "industry_id": "Company Discovery classifies it as {v}.",
    "employee_band": "Company Discovery records its size as {v} employees.",
    "revenue_band": "Its revenue band is {v} in US dollars.",
}


def short_name(name: str) -> str:
    """'Merlion Freight Pte. Ltd' -> 'Merlion Freight' (legal suffixes break sentence splitting)."""
    return " ".join(_SUFFIX.sub(" ", name).split()) or name


def fact_evidence(company: Company) -> dict[str, str]:
    out = {}
    for f in company.facts:
        value = industry_label(f.value) if f.field == "industry_id" else f.value
        template = FACT_SENTENCES.get(f.field, "{field}: {v}.")
        out[f.id] = template.format(name=short_name(company.row["name"]), v=value, field=f.field)
    return out


def cite(sentence: str, *ids: str) -> str:
    s = sentence.strip()
    end = s[-1] if s and s[-1] in ".!?" else "."
    body = s[:-1] if s and s[-1] in ".!?" else s
    return body + " " + "".join(f"[c:{i}]" for i in ids if i) + end


def _pick(pairs: list[tuple[str, Chunk]], n: int, used: set[str]) -> list[str]:
    out = []
    for s, c in pairs:
        if s in used:
            continue
        used.add(s)
        out.append(cite(s, c.id))
        if len(out) >= n:
            break
    return out


def _sentences(chunks: list[Chunk]) -> list[tuple[str, Chunk]]:
    return [(s, c) for c in chunks for s in split_sentences(c.text)]


def extractive_sections(company: Company, chunks: list[Chunk], index: HybridIndex,
                        profile: CompanyProfile, signals: list[Signal], depth: DepthCfg,
                        sections: list[SectionCfg]) -> dict[str, list[str]]:
    n, k = depth.sentences_per_section, depth.chunks_per_section
    facts = fact_evidence(company)
    used: set[str] = set()
    q = {s.key: s.query for s in sections}
    out: dict[str, list[str]] = {}

    about = [c for c in chunks if "/about" in c.url]
    overview = _pick(_sentences(about), n, used)
    overview += [cite(facts[f], f) for f in ("f.founded_year", "f.city", "f.employee_band",
                                               "f.revenue_band") if f in facts]
    out["company_overview"] = overview

    hits = [c for c, _ in index.search(q.get("business_offerings", ""), k)]
    offer_pages = [c for c in chunks if re.search(r"/(products|services|capabilities|solutions)", c.url)]
    biz = (_sentences(offer_pages) + extract.sentences_with(hits, "products")
           + extract.sentences_with(hits, "business_model"))
    out["business_offerings"] = _pick(biz, n, used)

    tech = [(s, c) for s, c in _sentences(chunks)
            if extract.tech_mentions([Chunk(c.id, c.url, c.title, c.published_at, s)])]
    tech += [(s, c) for s, c in _sentences(chunks) if extract.TECH_WORDS.search(s)]
    out["technology"] = _pick(tech, n, used)

    news = sorted([c for c in chunks if c.published_at and "/news/" in c.url], key=lambda c: c.id)
    news = sorted(news, key=lambda c: c.published_at, reverse=True)      # stable: newest first
    firsts, seen = [], set()
    for c in news:
        if c.url not in seen:
            seen.add(c.url)
            firsts.append((split_sentences(c.text)[0], c))
    out["developments"] = _pick(firsts, n, used)

    hits = [c for c, _ in index.search(q.get("challenges", ""), k)]
    ch = extract.sentences_with(hits, "challenge") + extract.sentences_with(hits, "investment")
    challenges = _pick(ch, n, used)
    dx = profile.dx_opportunities
    if dx.value:
        challenges.append(cite(str(dx.value), *dx.citations[:2]))
    out["challenges"] = challenges

    summary = []
    for key in ("company_overview", "developments", "challenges"):
        first = next((s for s in out.get(key, []) if not s.startswith("Inferred:")), None)
        if first:
            summary.append(first)
    if signals:
        top = signals[0]
        summary.append(cite(f"Inferred: the strongest current signal is {top.type.replace('_', ' ')}.",
                            top.citation))
    out["executive_summary"] = summary
    return out


def llm_sections(company: Company, index: HybridIndex, depth: DepthCfg,
                 sections: list[SectionCfg], gateway: LLMGateway,
                 feedback: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    template = (PROMPTS / "v1.md").read_text().split("## research.section", 1)[1].split("## ", 1)[0]
    facts = fact_evidence(company)
    fact_block = "\n".join(f"[c:{i}] {t}" for i, t in facts.items())
    out: dict[str, list[str]] = {}
    for sec in sections:
        if sec.from_track or sec.key in ("engagement", "executive_summary"):
            continue
        hits = index.search(sec.query or sec.title, depth.chunks_per_section)
        sources = "\n".join(f"[c:{c.id}] ({c.url}) {c.text}" for c, _ in hits)
        prompt = (template.replace("{company}", company.row["name"])
                  .replace("{max_sentences}", str(depth.sentences_per_section))
                  .replace("{section_title}", sec.title).replace("{section_focus}", sec.query)
                  .replace("{facts}", fact_block).replace("{sources}", sources))
        if feedback and feedback.get(sec.key):
            prompt += "\nThe previous draft failed review. Do not repeat these sentences:\n" + \
                "\n".join(f"- {s}" for s in feedback[sec.key])
        data = parse_json(gateway.call("research.section", prompt, tier="fast"))
        out[sec.key] = [str(s) for s in data.get("sentences", [])][: depth.sentences_per_section + 4]
    cited = [s for key in ("company_overview", "developments", "challenges") for s in out.get(key, [])[:2]]
    stmpl = (PROMPTS / "v1.md").read_text().split("## research.summary", 1)[1]
    prompt = stmpl.replace("{company}", company.row["name"]).replace("{sentences}", "\n".join(cited))
    data = parse_json(gateway.call("research.summary", prompt, tier="reasoning"))
    out["executive_summary"] = [str(s) for s in data.get("sentences", [])][:4]
    return out


def to_sections(drafts: dict[str, list[str]], sections: list[SectionCfg]) -> list[ReportSection]:
    from .evalgate import CITE

    out = []
    for sec in sections:
        sentences = drafts.get(sec.key, [])
        text = " ".join(sentences)
        out.append(ReportSection(
            key=sec.key, title=sec.title, text=text,
            citations=sorted({i for s in sentences for i in CITE.findall(s)}),
            confidence=0.0,
            inferred_statements=[s for s in sentences if s.startswith("Inferred:")],
        ))
    return out
