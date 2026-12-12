"""A2 orchestration (§4.5): one agent, two tracks as SEPARATE workflow steps.

    prepare  : resolve the company from A1 output -> SHARED crawl (fetched once, stored)
    execute  : LangGraph subgraph
                   START -> research (Track A) ─┐
                         -> contacts (Track B) ─┴-> join -> END
               research and contacts run in parallel, each with its own ScopedTools,
               ScopedStore, LLMGateway and RetryPolicy; neither can touch the other's
               tables or tools. The join fills report section 7 from Track B, writes
               section 8, re-runs the eval gate and saves a NEW report version.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from ..tools.registry import ToolRegistry
from .company_directory import Company, get_directory
from .contacts import titles
from .contacts.runner import run_contacts
from .crawl import CrawlResult, get_crawl, read_crawl
from .llm_gateway import LLMGateway
from .permissions import ScopedStore, ScopedTools, TransientToolError
from .platform import seed_sandbox
from .research import evalgate
from .research.report import cite
from .research.runner import ResearchDraft, persist_report, run_research
from .schemas import (AccountInput, AccountOutput, CitationRef, CompanyRef, ContactsOutput,
                      CrawlSummary, ResearchOutput)
from .settings import AccountCfg, get_account_cfg, get_account_env
from .store import Store, open_store

ROLE_LABELS = {
    "ceo_md": "CEO / MD", "cio_cto": "CIO / CTO", "cfo": "CFO", "coo": "COO", "chro": "CHRO",
    "cdo": "Chief Digital Officer", "head_it": "Head of IT", "head_procurement": "Head of Procurement",
    "head_operations": "Head of Operations", "head_supply_chain": "Head of Supply Chain",
    "head_hr": "Head of HR", "bu_head": "Business Unit Head",
}
SIGNAL_LABELS = {"expansion": "expansion", "hiring": "hiring", "tech_adoption": "technology adoption",
                 "leadership_change": "a leadership change", "erp_age": "an ageing ERP"}


def get_store() -> Store:
    return open_store(get_account_env().account_db_path)


@dataclass
class Prepared:
    run_id: str
    tenant_id: str
    company: Company
    inp: AccountInput
    crawl: CrawlResult
    crawl_tools: ScopedTools


def prepare(company: Company, inp: AccountInput, tenant_id: str, registry: ToolRegistry,
            refresh: bool = False) -> Prepared:
    cfg = get_account_cfg()
    store = get_store()
    seed_sandbox(store, tenant_id)
    tools = ScopedTools(registry, "shared_crawl", cfg.tracks["shared_crawl"])
    scoped = ScopedStore(store, tenant_id, "shared_crawl", cfg.tracks["shared_crawl"])
    crawl = get_crawl(company.id, company.domain, tools, scoped, refresh=refresh)
    return Prepared(str(uuid.uuid4()), tenant_id, company, inp, crawl, tools)


class RunState(TypedDict, total=False):
    prep: Prepared
    research: ResearchDraft
    contacts: ContactsOutput
    output: AccountOutput


class _Attempts:
    """Lets a node turn its LAST transient failure into a 'failed' status instead of
    crashing the whole run (RetryPolicy re-raises after max_attempts)."""

    def __init__(self) -> None:
        self.n: dict[tuple[str, str], int] = {}

    def next(self, run_id: str, track: str) -> int:
        key = (run_id, track)
        self.n[key] = self.n.get(key, 0) + 1
        return self.n[key]


def _gateway(cfg: AccountCfg, track: str, tenant_id: str, depth: str) -> LLMGateway:
    return LLMGateway(
        track=track, purposes=cfg.tracks[track].llm_purposes,
        allowed_tiers=cfg.tenant(tenant_id).allowed_model_tiers,
        max_calls=cfg.depth[depth].max_llm_calls,
        offline_handlers={"contacts.title": titles.offline_title_model},
    )


def build_subgraph(registry: ToolRegistry, cfg: AccountCfg, today: date | None = None,
                   recorder: list | None = None):
    attempts = _Attempts()
    store = get_store()

    def research(state: RunState) -> RunState:
        p = state["prep"]
        n = attempts.next(p.run_id, "research")
        scoped = ScopedStore(store, p.tenant_id, "research", cfg.tracks["research"])
        gateway = _gateway(cfg, "research", p.tenant_id, p.inp.depth)
        try:
            pages = read_crawl(p.company.id, ScopedStore(store, p.tenant_id, "research",
                                                         cfg.tracks["research"]))
            draft = run_research(p.company, pages, cfg, p.inp.depth, scoped, gateway, today)
        except TransientToolError as exc:
            if n < cfg.tracks["research"].retries.max_attempts:
                raise
            draft = ResearchDraft(output=ResearchOutput(status="failed", error=str(exc)))
        except Exception as exc:  # noqa: BLE001 - one track failing must not sink the other
            draft = ResearchDraft(output=ResearchOutput(status="failed", error=f"{type(exc).__name__}: {exc}"))
        if recorder is not None:
            recorder.extend(gateway.records)
        return {"research": draft}

    def contacts(state: RunState) -> RunState:
        p = state["prep"]
        n = attempts.next(p.run_id, "contacts")
        tools = ScopedTools(registry, "contacts", cfg.tracks["contacts"])
        scoped = ScopedStore(store, p.tenant_id, "contacts", cfg.tracks["contacts"])
        gateway = _gateway(cfg, "contacts", p.tenant_id, p.inp.depth)
        try:
            pages = read_crawl(p.company.id, scoped)
            out = run_contacts(p.company, pages, p.inp, cfg, cfg.tenant(p.tenant_id), tools, scoped,
                               gateway)
        except TransientToolError as exc:
            if n < cfg.tracks["contacts"].retries.max_attempts:
                raise
            out = ContactsOutput(status="failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001
            out = ContactsOutput(status="failed", error=f"{type(exc).__name__}: {exc}")
        if recorder is not None:
            recorder.extend(gateway.records)
        return {"contacts": out}

    def join(state: RunState) -> RunState:
        p = state["prep"]
        out = join_tracks(p, state["research"], state["contacts"], cfg, store)
        return {"output": out}

    def policy(track: str) -> RetryPolicy:
        r = cfg.tracks[track].retries
        return RetryPolicy(max_attempts=r.max_attempts, initial_interval=r.backoff_seconds,
                           jitter=False, retry_on=TransientToolError)

    g = StateGraph(RunState)
    g.add_node("research", research, retry_policy=policy("research"))
    g.add_node("contacts", contacts, retry_policy=policy("contacts"))
    g.add_node("join", join)
    g.add_edge(START, "research")
    g.add_edge(START, "contacts")
    g.add_edge(["research", "contacts"], "join")
    g.add_edge("join", END)
    return g.compile()


def _section7(contacts: ContactsOutput) -> tuple[list[str], dict[str, str], dict[str, CitationRef]]:
    if contacts.status != "completed":
        return (["Inferred: the contacts track did not complete, so decision-makers are pending."],
                {}, {})
    sentences, evidence, refs = [], {}, {}
    for i, c in enumerate(contacts.contacts[:8], start=1):
        cid = f"cs.{i}"
        state = "contactable" if c.contactable else "not yet contactable"
        text = (f"{c.full_name} is {c.title}, a {ROLE_LABELS.get(c.target_role or '', 'senior')} "
                f"decision-maker; email status {c.email_status}; {state}.")
        evidence[cid] = text
        refs[cid] = CitationRef(kind="contact_source", url=c.sources[0].source_url,
                                title=f"{c.sources[0].source_code}: {c.title}", snippet=None)
        sentences.append(cite(text, cid))
    if not sentences:
        sentences = ["Inferred: no decision-maker in the target roles was found in authorised sources."]
    return sentences, evidence, refs


def _section8(research: ResearchOutput, contacts: ContactsOutput) -> list[str]:
    out = []
    if research.signals:
        s = research.signals[0]
        out.append(cite(f"Inferred: open with {SIGNAL_LABELS[s.type]}, the strongest current signal.",
                        s.citation))
    if research.profile and research.profile.potential_investments.value:
        ids = research.profile.potential_investments.citations[:1]
        out.append(cite("Inferred: align the proposal with the investment plans the company has published.",
                        *ids))
    if research.profile and research.profile.dx_opportunities.value:
        out.append(cite("Inferred: lead with the transformation opportunities in section 6.",
                        *research.profile.dx_opportunities.citations[:1]))
    ok = [c for c in contacts.contacts if c.contactable]
    if ok:
        out.append(f"Inferred: start with {ok[0].full_name} ({ok[0].title}), the most senior "
                   f"contactable decision-maker.")
    elif contacts.contacts:
        out.append("Inferred: no decision-maker is contactable yet; record a lawful basis "
                   "(consent or a legitimate-interest assessment) before any outreach.")
    return out


def join_tracks(p: Prepared, draft: ResearchDraft, contacts: ContactsOutput, cfg: AccountCfg,
                store: Store) -> AccountOutput:
    research = draft.output
    if research.status != "failed" and research.report and research.eval:
        s7, ev7, refs7 = _section7(contacts)
        s8 = _section8(research, contacts)
        extra = {"decision_makers": s7, "engagement": s8}
        by_key = {s.key: s for s in research.report.sections}
        final = []
        for sc in cfg.report_sections:
            if sc.key in by_key:
                final.append(by_key[sc.key])
            else:
                sents = extra.get(sc.key, [])
                final.append(evalgate_section(sc.key, sc.title, sents))
        evidence = {**draft.evidence, **ev7}
        required = [s.key for s in cfg.report_sections
                    if s.cite_required and not s.from_track and s.key != "executive_summary"]
        gate = cfg.eval_gate
        result, checks = evalgate.evaluate(final, evidence, required, gate.min_citation_coverage,
                                           gate.max_hallucination_rate, gate.support_threshold,
                                           research.eval.attempts)
        conf_by_key = {s.key: s.confidence for s in research.report.sections}
        final = [s.model_copy(update={"confidence": conf_by_key.get(s.key, _conf(s.key, checks))})
                 for s in final]
        passed = result.passed and research.status == "saved"
        if research.status == "blocked":
            result = research.eval
        research = research.model_copy(update={
            "status": "saved" if passed else "blocked",
            "report": research.report.model_copy(update={"sections": final}),
            "eval": result,
            "citations": {**research.citations, **refs7},
        })
    scoped = ScopedStore(store, p.tenant_id, "research", cfg.tracks["research"])
    version = persist_report(scoped, p.company.id, p.run_id, research) \
        if research.status != "failed" else None
    if version:
        research = research.model_copy(update={
            "version": version, "report": research.report.model_copy(update={"version": version})})
    return AccountOutput(
        run_id=p.run_id,
        company=CompanyRef(id=p.company.id, name=p.company.row["name"], domain=p.company.domain,
                           country=p.company.country),
        depth=p.inp.depth,
        crawl=CrawlSummary(pages=len(p.crawl.pages), fetched=p.crawl.fetched,
                           fetch_calls=p.crawl.fetch_calls),
        research=research, contacts=contacts,
        meta={"company_directory": get_directory().origin, "tenant_id": p.tenant_id},
    )


def _conf(key: str, checks: list[evalgate.SentenceCheck]) -> float:
    factual = [c for c in checks if c.section == key and not c.inferred]
    if not factual:
        return 0.0
    return round(sum(0.0 if c.flag else c.support for c in factual) / len(factual), 2)


def evalgate_section(key: str, title: str, sentences: list[str]):
    from .research.report import to_sections
    from .settings import SectionCfg

    return to_sections({key: sentences}, [SectionCfg(key=key, title=title)])[0]


def execute(p: Prepared, registry: ToolRegistry, today: date | None = None,
            recorder: list | None = None) -> AccountOutput:
    cfg = get_account_cfg()
    graph = build_subgraph(registry, cfg, today, recorder)
    final: dict[str, Any] = graph.invoke({"prep": p})
    return final["output"]


def run_account(company: Company, inp: AccountInput, tenant_id: str, registry: ToolRegistry,
                today: date | None = None, recorder: list | None = None,
                refresh: bool = False) -> AccountOutput:
    return execute(prepare(company, inp, tenant_id, registry, refresh), registry, today, recorder)
