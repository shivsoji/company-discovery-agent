"""Track A workflow: ingest -> index -> profile -> signals -> report -> eval gate.

run_research() never writes the report: the gate result and the drafted sections
go to the JOIN, which adds section 7 from Track B, re-checks, and only then saves a
NEW version (persist_report). A blocked report is never saved; the run is logged.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from statistics import mean

from ..company_directory import Company
from ..crawl import Page
from ..llm_gateway import LLMGateway
from ..permissions import ScopedStore
from ..schemas import (CitationRef, CompanyProfile, IntelligenceReport, LLMUsage, QuarantineFlag,
                       ReportSection, ResearchOutput, Signal)
from ..settings import AccountCfg
from ..store import now
from . import evalgate, report
from .index import HybridIndex, chunk_pages
from .profile import build_profile
from .signals import detect


@dataclass
class ResearchDraft:
    """What Track A hands to the join."""
    output: ResearchOutput
    sections: list[ReportSection] = field(default_factory=list)
    evidence: dict[str, str] = field(default_factory=dict)


def _section_confidence(sections: list[ReportSection], checks: list[evalgate.SentenceCheck],
                        required: list[str]) -> tuple[list[ReportSection], float]:
    out, confs = [], []
    for sec in sections:
        factual = [c for c in checks if c.section == sec.key and not c.inferred]
        conf = round(mean(c.support if not c.flag else 0.0 for c in factual), 2) if factual else 0.0
        out.append(sec.model_copy(update={"confidence": conf}))
        if sec.key in required or sec.key == "executive_summary":
            confs.append(conf)
    overall = round(mean(confs), 3) if confs else 0.0
    return out, overall


def run_research(company: Company, pages: list[Page], cfg: AccountCfg, depth_name: str,
                 store: ScopedStore, gateway: LLMGateway, today: date | None = None) -> ResearchDraft:
    today = today or datetime.now(UTC).date()
    depth = cfg.depth[depth_name]
    gate = cfg.eval_gate

    # ingest: chunk + store + index (writes Track A's own table only)
    chunks = chunk_pages(pages)
    with store.transaction():
        store.delete("chunks", {"company_id": company.id})
        for c in chunks:
            store.insert("chunks", {"company_id": company.id, "chunk_id": c.id, "url": c.url,
                                    "title": c.title, "published_at": c.published_at, "text": c.text})
    index = HybridIndex(chunks)

    facts = report.fact_evidence(company)
    evidence = {c.id: c.text for c in chunks} | facts
    citations = {c.id: CitationRef(kind="chunk", url=c.url, title=c.title, snippet=c.text[:240])
                 for c in chunks}
    for f in company.facts:
        citations[f.id] = CitationRef(kind="fact", url=f.source_url, title=f"A1 {f.source_code}",
                                      snippet=facts[f.id])

    signals: list[Signal] = detect(chunks, today)
    profile: CompanyProfile = build_profile(company, chunks, index, signals, today.year)

    gated = [s for s in cfg.report_sections if not s.from_track and s.key != "engagement"]
    required = [s.key for s in gated if s.cite_required and s.key != "executive_summary"]
    if gateway.live:
        drafts = report.llm_sections(company, index, depth, cfg.report_sections, gateway)
    else:
        drafts = report.extractive_sections(company, chunks, index, profile, signals, depth,
                                            cfg.report_sections)
    sections = report.to_sections(drafts, gated)

    attempts = 1
    result, checks = evalgate.evaluate(sections, evidence, required, gate.min_citation_coverage,
                                       gate.max_hallucination_rate, gate.support_threshold, attempts)
    while not result.passed and attempts <= gate.max_regenerations:
        attempts += 1
        if gateway.live and any(c.flag for c in checks):
            feedback: dict[str, list[str]] = {}
            for c in checks:
                if c.flag:
                    feedback.setdefault(c.section, []).append(c.sentence)
            drafts = report.llm_sections(company, index, depth, cfg.report_sections, gateway, feedback)
            sections = report.to_sections(drafts, gated)
        else:
            sections = evalgate.repair(sections, checks)
        result, checks = evalgate.evaluate(sections, evidence, required, gate.min_citation_coverage,
                                           gate.max_hallucination_rate, gate.support_threshold,
                                           attempts)
    sections, overall = _section_confidence(sections, checks, required)

    quarantined = [QuarantineFlag(url=p.url, **q) for p in pages for q in p.quarantined]
    out = ResearchOutput(
        status="saved" if result.passed else "blocked",
        profile=profile,
        report=IntelligenceReport(sections=sections, confidence=overall,
                                  prompt_version=cfg.prompt_version,
                                  mode="live-llm" if gateway.live else "offline-extractive",
                                  generated_at=datetime.now(UTC)),
        signals=signals, eval=result, citations=citations, quarantined=quarantined,
        llm=LLMUsage(**gateway.usage.model_dump()),
    )
    return ResearchDraft(output=out, sections=sections, evidence=evidence)


def persist_report(store: ScopedStore, company_id: str, run_id: str, out: ResearchOutput) -> int | None:
    """Saves a NEW version when the gate passed; always logs the run. Returns the version."""
    version = None
    with store.transaction():
        if out.status == "saved" and out.report and out.profile and out.eval:
            rows = store.select("company_intelligence", {"company_id": company_id},
                                order_by="version DESC")
            version = (rows[0]["version"] + 1) if rows else 1
            store.insert("company_intelligence", {
                "company_id": company_id, "version": version, "run_id": run_id,
                "profile_json": out.profile.model_dump(mode="json"),
                "report_json": out.report.model_dump(mode="json"),
                "eval_json": out.eval.model_dump(mode="json"),
                "citations_json": {k: v.model_dump(mode="json") for k, v in out.citations.items()},
                "confidence": out.report.confidence, "prompt_version": out.report.prompt_version,
                "created_at": now(),
            })
            for s in out.signals:
                store.insert("company_signals", {
                    "company_id": company_id, "version": version, "type": s.type,
                    "summary": s.summary, "source_url": s.source_url,
                    "observed_at": s.observed_at, "strength": s.strength,
                })
        store.insert("research_runs", {
            "run_id": run_id, "company_id": company_id, "status": out.status,
            "attempts": out.eval.attempts if out.eval else 0,
            "eval_json": json.dumps(out.eval.model_dump(mode="json") if out.eval else {}),
            "created_at": now(),
        })
    return version


def report_versions(store: ScopedStore, company_id: str) -> list[dict]:
    return store.select("company_intelligence", {"company_id": company_id}, order_by="version")

