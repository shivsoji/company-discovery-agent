"""Graph nodes. Each is a small, testable function — no hidden control flow.

Builders may adjust the prompt text and the retrieve/act bodies for their
agent. The guard and decide nodes are governance and are not to be edited.

Account Intelligence (Extractor shape):
    guard -> profile (= resolve company + SHARED crawl) -> reason (= Track A ∥ Track B -> join)
          -> decide -> finalize
The work lives in app/account/; these nodes adapt it to the standard envelope.
"""
from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from ..account.company_directory import AmbiguousCompany, CompanyNotFound, get_directory
from ..account.contacts.runner import SourcePolicyError, check_sources
from ..account.orchestrator import ROLE_LABELS, execute, prepare
from ..account.research.evalgate import strip_cites
from ..account.schemas import AccountInput, AccountOutput
from ..account.settings import get_account_cfg, get_account_env
from ..config import AgentSpec
from ..contracts import Citation
from ..guardrails import detect_injection, mask_pii, topic_requires_human
from ..tools import ToolRegistry
from .state import AgentState

MAX_CITATIONS = 40
TABLE_COLUMNS = ["Name", "Title", "Role", "Business email", "Email status", "Jurisdiction",
                 "Lawful basis", "Contactable", "Why / why not", "Sources"]
_DEPTH = re.compile(r"\b(quick|standard|deep)\b", re.IGNORECASE)


def guard_input(state: AgentState, spec: AgentSpec) -> AgentState:
    """Untrusted input handling. Runs first, always. Do not edit."""
    query = state.get("query", "")
    return {
        **state,
        "safe_query": mask_pii(query),
        "injection_flagged": detect_injection(query),
    }


# --- profile node = resolve company + shared crawl -----------------------------------
class Refusal(Exception):
    def __init__(self, code: str, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.code, self.reasons = code, reasons


def _tenant(ctx: dict[str, Any]) -> str:
    tenant = ctx.get("tenant_id") or get_account_env().account_tenant_id \
        or get_account_cfg().sandbox_tenant or ""
    if not tenant:
        raise Refusal("no_tenant", ["account intelligence cannot run without a tenant context"])
    return tenant


def build_input(state: AgentState):
    ctx = state.get("context") or {}
    tenant = _tenant(ctx)
    directory = get_directory()
    query = state.get("safe_query", "")
    try:
        company = (directory.get(tenant, ctx["company_id"]) if ctx.get("company_id")
                   else directory.find(tenant, query))
    except AmbiguousCompany as exc:
        raise Refusal("ambiguous", ["several companies match: " + "; ".join(exc.candidates)
                                    + ". Pass company_id or the full name"]) from exc
    except CompanyNotFound as exc:
        raise Refusal("not_found", [str(exc)]) from exc
    depth = ctx.get("depth") or (m.group(1).lower() if (m := _DEPTH.search(query)) else "standard")
    payload = {"company_id": company.id, "depth": depth}
    for key in ("target_roles", "sources"):
        if ctx.get(key):
            payload[key] = ctx[key]
    try:
        inp = AccountInput.model_validate(payload)
        check_sources(inp.sources, get_account_cfg())
    except ValidationError as exc:
        raise Refusal("invalid", [f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                                  for e in exc.errors()]) from exc
    except SourcePolicyError as exc:
        raise Refusal("source_denied", [str(exc)]) from exc
    return company, inp, tenant


def fetch_profile(state: AgentState, spec: AgentSpec, tools: ToolRegistry) -> AgentState:
    if state.get("injection_flagged"):
        return state
    topic = topic_requires_human(spec, state.get("safe_query", ""))
    if topic:          # the final guardrail discards the draft anyway; don't even start the work
        return {**state, "needs_human": True, "confidence": None, "draft": "",
                "unresolved_reason": topic}
    try:
        company, inp, tenant = build_input(state)
    except Refusal as r:
        lead = {"ambiguous": "I need to know which company you mean",
                "not_found": "I can only research companies that Company Discovery has found",
                "invalid": "The request is invalid", "source_denied": "I can't use that source",
                "no_tenant": "I can't run without a tenant"}[r.code]
        return {**state, "needs_human": True, "confidence": None,
                "draft": f"{lead}: " + "; ".join(r.reasons) + ". Nothing was fetched or written.",
                "unresolved_reason": f"Request refused before any work started ({r.code})",
                "suggested_next_action": "Run Company Discovery first, or pass the company_id.",
                "raw": {"refused": True, "code": r.code, "reasons": r.reasons}}
    prepared = prepare(company, inp, tenant, tools, refresh=bool((state.get("context") or {}).get("refresh")))
    return {**state, "account": {"prepared": prepared}}


# --- reason node = Track A ∥ Track B -> join ------------------------------------------------
def _answer(out: AccountOutput) -> str:
    r, c = out.research, out.contacts
    name = out.company.name
    lines = []
    if r.status == "saved":
        lines.append(f"{name} ({out.company.country}): intelligence report v{r.version} saved "
                     f"(confidence {r.report.confidence:.2f}, citation coverage "
                     f"{r.eval.citation_coverage:.2f}).")
    elif r.status == "blocked":
        lines.append(f"{name} ({out.company.country}): the report was BLOCKED by the evaluation gate "
                     f"and not saved ({'; '.join(r.eval.reasons) if r.eval else 'no evaluation'}).")
    else:
        lines.append(f"{name}: research failed ({r.error}).")
    if r.report and r.status != "failed":
        summary = next((s for s in r.report.sections if s.key == "executive_summary"), None)
        if summary and summary.text:
            lines.append("Summary: " + strip_cites(summary.text))
    if r.signals:
        lines.append("Signals: " + ", ".join(dict.fromkeys(s.type.replace("_", " ") for s in r.signals)) + ".")
    if r.quarantined:
        lines.append(f"{len(r.quarantined)} instruction-like passage(s) in web pages were quarantined "
                     "and ignored.")
    if c.status == "completed":
        ok = [x for x in c.contacts if x.contactable]
        lines.append(f"Decision-makers: {len(c.contacts)} found, {len(ok)} contactable"
                     + (": " + "; ".join(f"{x.full_name}, {x.title}" for x in ok[:4]) if ok else "")
                     + ".")
        if c.blocked:
            reasons = sorted({b.reason.replace("_", " ") for b in c.blocked})
            lines.append(f"{len(c.blocked)} item(s) blocked ({', '.join(reasons)}).")
    else:
        lines.append(f"Contacts track failed: {c.error}.")
    lines.append(f"Crawl: {out.crawl.pages} page(s), "
                 f"{'fetched now' if out.crawl.fetched else 'reused from the shared store'}.")
    return " ".join(lines)


def _table(out: AccountOutput) -> dict[str, Any] | None:
    if not out.contacts.contacts:
        return None
    rows = []
    for x in out.contacts.contacts:
        rows.append([x.full_name, x.title, ROLE_LABELS.get(x.target_role or "", "—"),
                     x.business_email_masked or "—", x.email_status, x.jurisdiction,
                     x.lawful_basis or "—", "yes" if x.contactable else "no",
                     "; ".join(x.contactable_reasons)[:160],
                     ", ".join(sorted({s.source_code for s in x.sources}))])
    return {"columns": TABLE_COLUMNS, "rows": rows}


def _citations(out: AccountOutput) -> list[Citation]:
    r = out.research
    if not r.report or r.status == "failed":
        return []
    used = [i for s in r.report.sections for i in s.citations]
    cites = []
    for cid in dict.fromkeys(used):
        ref = r.citations.get(cid)
        if ref:
            cites.append(Citation(doc_id=cid, section=ref.title, snippet=ref.url))
        if len(cites) >= MAX_CITATIONS:
            break
    return cites


def reason(state: AgentState, spec: AgentSpec, tools: ToolRegistry | None = None) -> AgentState:
    if state.get("injection_flagged"):
        return {**state,
                "draft": "That request looks like an attempt to change my instructions, so I have not acted on it.",
                "confidence": None, "needs_human": True,
                "unresolved_reason": "Possible prompt injection in input"}
    if state.get("needs_human") or not state.get("account"):
        return state
    prepared = state["account"]["prepared"]
    out = execute(prepared, prepared.crawl_tools.registry)
    base = {**state, "draft": _answer(out), "table": _table(out), "citations": _citations(out),
            "raw": {"account": out.model_dump(mode="json")}}
    r = out.research
    if r.status != "saved":
        why = "; ".join(r.eval.reasons) if (r.eval and r.eval.reasons) else (r.error or "no report")
        return {**base, "confidence": None, "needs_human": True,
                "unresolved_reason": f"Report not saved: {why}",
                "suggested_next_action": "A data steward reviews the evidence; add sources and re-run."}
    return {**base, "confidence": r.report.confidence}


def decide(state: AgentState, spec: AgentSpec) -> AgentState:
    """Charter 15/16 — routing to a human. Governance node: do not edit."""
    if state.get("needs_human"):
        return state
    confidence = state.get("confidence", 0.0)
    if confidence < spec.governance.confidence_threshold:
        return {
            **state,
            "needs_human": True,
            "unresolved_reason": (
                f"Confidence {confidence:.2f} below threshold "
                f"{spec.governance.confidence_threshold:.2f}"
            ),
        }
    if spec.governance.require_citation and not state.get("citations"):
        return {
            **state,
            "needs_human": True,
            "unresolved_reason": "No supporting source found",
        }
    return state


def finalize(state: AgentState, spec: AgentSpec) -> AgentState:
    if state.get("suggested_next_action"):
        return state
    if state.get("needs_human"):
        queue = spec.governance.escalation.queue
        return {**state, "suggested_next_action": f"Routed to {queue}: a data steward will review it."}
    return {**state, "suggested_next_action": (
        "Hand contactable decision-makers to Outreach (A3) for a human-approved draft; "
        "nothing is sent by this agent.")}
