"""Graph nodes. Each is a small, testable function — no hidden control flow.

Builders may adjust the prompt text and the retrieve/act bodies for their
agent. The guard and decide nodes are governance and are not to be edited.

Company Discovery (Extractor shape):
    guard -> profile (= COLLECT) -> reason (= RESOLVE & WRITE) -> decide -> finalize
The heavy lifting lives in app/discovery/; these nodes only adapt it to the
graph state and the standard response envelope.
"""
from __future__ import annotations

from statistics import mean
from typing import Any

from pydantic import ValidationError

from ..config import AgentSpec, get_settings
from ..contracts import Citation
from ..discovery import planner, query_parser, taxonomy
from ..discovery.runner import collect, make_idempotency_key, resolve
from ..discovery.schemas import DiscoveryInput, DiscoveryOutput, ICPCriteria
from ..discovery.settings import get_discovery_cfg, get_discovery_env
from ..guardrails import detect_injection, mask_pii
from ..llm import call_text, get_model
from ..tools import ToolRegistry
from .state import AgentState

MAX_CITATIONS = 40
TABLE_COLUMNS = ["Company", "Domain", "Country", "City", "Industry", "Founded",
                 "Employees", "Revenue", "Confidence", "Status"]


def guard_input(state: AgentState, spec: AgentSpec) -> AgentState:
    """Untrusted input handling. Runs first, always. Do not edit."""
    query = state.get("query", "")
    return {
        **state,
        "safe_query": mask_pii(query),
        "injection_flagged": detect_injection(query),
    }


# --- profile node = COLLECT -------------------------------------------------------
class Refusal(Exception):
    def __init__(self, code: str, reasons: list[str], criteria: dict[str, Any] | None = None):
        super().__init__("; ".join(reasons))
        self.code, self.reasons, self.criteria = code, reasons, criteria or {}


def _friendly(err: ValidationError) -> list[str]:
    out = []
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"] if p != "criteria")
        if loc == "countries" and e["type"] in ("too_short", "missing"):
            supported = ", ".join(sorted(taxonomy.COUNTRY_NAMES))
            out.append(f"no supported country found in the request (supported: {supported})")
            continue
        msg = str(e["msg"]).removeprefix("Value error, ")
        out.append(f"{loc}: {msg}" if loc else msg)
    return out


def _tenant(ctx: dict[str, Any]) -> str:
    tenant = ctx.get("tenant_id") or get_discovery_env().discovery_tenant_id \
        or get_discovery_cfg().sandbox_tenant or ""
    if not tenant:
        raise Refusal("no_tenant", ["discovery cannot run without a tenant context"])
    return tenant


def build_input(state: AgentState) -> tuple[DiscoveryInput, str, dict[str, Any]]:
    """Request -> validated DiscoveryInput. Raises Refusal BEFORE any job starts."""
    cfg = get_discovery_cfg()
    ctx = state.get("context") or {}
    tenant = _tenant(ctx)

    if isinstance(ctx.get("criteria"), dict):          # structured, from the ICP form (GO-02)
        criteria_in = dict(ctx["criteria"])
        requested = list(ctx.get("sources") or []) or None
        max_results = ctx.get("max_results", 500)
    else:                                              # a sentence, from the demo surface / evals
        parsed = query_parser.parse(state.get("safe_query", ""))
        if parsed.is_thin and get_settings().agent_mode == "live":
            filled = query_parser.parse_with_model(
                state.get("safe_query", ""), get_model("fast"), call_text
            )
            if filled:
                parsed.criteria = {**filled, **parsed.criteria}
        criteria_in = parsed.criteria
        requested = parsed.sources or None
        max_results = parsed.max_results or 500

    try:
        criteria = ICPCriteria.model_validate(criteria_in)
    except ValidationError as err:
        raise Refusal("icp_invalid", _friendly(err), criteria_in) from err
    if not isinstance(max_results, int) or not 1 <= max_results <= 500:
        raise Refusal("icp_invalid", [f"max_results must be 1–500, got {max_results}"], criteria_in)

    try:
        plan = planner.plan(cfg, tenant, criteria.countries, requested)
    except planner.PolicyError as err:
        raise Refusal("licence_denied", [str(err)], criteria_in) from err
    sources = requested or planner.sources_in(plan)
    if not planner.sources_in(plan):
        raise Refusal("no_source", [
            "no licensed source covers " + ", ".join(criteria.countries)
        ], criteria_in)

    key = ctx.get("idempotency_key") or make_idempotency_key(
        tenant, criteria, sources, max_results, cfg.version
    )
    try:
        inp = DiscoveryInput(criteria=criteria, sources=sources, max_results=max_results,
                             idempotency_key=key)
    except ValidationError as err:
        raise Refusal("icp_invalid", _friendly(err), criteria_in) from err
    return inp, tenant, criteria_in


def fetch_profile(state: AgentState, spec: AgentSpec, tools: ToolRegistry) -> AgentState:
    """COLLECT: validate the ICP, check licences, plan, call connectors.
    The ONE real integration (Companies House) is called here, via the registry."""
    if state.get("injection_flagged"):
        return state
    try:
        inp, tenant, criteria_in = build_input(state)
    except Refusal as r:
        lead = {
            "icp_invalid": "I can't start this discovery job because the criteria are invalid",
            "licence_denied": "I can't use that source",
            "no_source": "I have no licensed source for that",
            "no_tenant": "I can't run without a tenant",
        }[r.code]
        return {
            **state,
            "needs_human": True,
            "confidence": None,  # not a scored result; keeps the refusal reason visible
            "draft": f"{lead}: " + "; ".join(r.reasons) + ". Nothing was searched or written.",
            "unresolved_reason": f"Request refused before any job started ({r.code})",
            "suggested_next_action": "Correct the ICP on GO-02 and resubmit.",
            "raw": {"refused": True, "code": r.code, "reasons": r.reasons,
                    "criteria_read": r.criteria},
        }
    collected = collect(inp, tenant, tools.call)
    return {**state, "discovery": {"collected": collected, "criteria_read": criteria_in,
                                   "tenant_id": tenant}}


# --- reason node = RESOLVE & WRITE ----------------------------------------------------
def _describe(c: ICPCriteria) -> str:
    parts = [", ".join(taxonomy.INDUSTRIES[i]["label"] for i in c.industries) or "Any industry"]
    parts.append(", ".join(c.states_or_cities) if c.states_or_cities
                 else ", ".join(taxonomy.COUNTRY_NAMES.get(x, x) for x in c.countries))
    if c.founded_after is not None:
        parts.append(f"founded after {c.founded_after}")
    if c.founded_before is not None:
        parts.append(f"founded before {c.founded_before}")
    if c.employee_bands:
        parts.append("employees " + "/".join(c.employee_bands))
    if c.revenue_bands:
        parts.append("revenue " + "/".join(c.revenue_bands))
    if c.keywords:
        parts.append("keywords " + ", ".join(c.keywords))
    return " · ".join(parts)


def _answer(out: DiscoveryOutput, c: ICPCriteria, threshold: float) -> str:
    cfg = get_discovery_cfg()
    s, n = out.stats, len(out.companies)
    used = sorted({cfg.sources[code].label for codes in out.plan.values() for code in codes})
    if out.replayed:
        lead = (f"This job already ran (key {out.idempotency_key[:18]}…). Returning the stored "
                f"result of {n} compan{'y' if n == 1 else 'ies'}; nothing new was written.")
        return lead
    if n == 0:
        return (f"No company matched {_describe(c)} in the licensed sources "
                f"({', '.join(used)}). Nothing is invented to fill the gap.")
    found = f"Found {n} compan{'y' if n == 1 else 'ies'} matching {_describe(c)}: "
    lines = [found + f"{s.written} new, {s.merged_into_existing} already in the database."]
    top = [co.name for co in out.companies[:5]]
    lines.append("Top matches: " + ", ".join(top)
                 + (f" and {n - len(top)} more." if n > len(top) else "."))
    if s.deduplicated:
        lines.append(f"{s.deduplicated} duplicate source record"
                     f"{' was' if s.deduplicated == 1 else 's were'} merged.")
    if s.flagged_low_confidence:
        lines.append(f"{s.flagged_low_confidence} flagged for the verification queue "
                     f"(confidence below {threshold:.2f}).")
    if s.sent_to_review:
        lines.append(f"{s.sent_to_review} similar-name pair(s) sent to dedupe review, not merged.")
    if s.errors_by_source:
        lines.append("Partial result, these sources failed: "
                     + "; ".join(f"{k}: {v}" for k, v in s.errors_by_source.items()) + ".")
    lines.append("Sources: " + ", ".join(used) + ".")
    return " ".join(lines)


def _table(out: DiscoveryOutput) -> dict[str, Any] | None:
    if not out.companies:
        return None
    rows = []
    for co in out.companies:
        rows.append([
            co.name, co.domain or "—", co.country, co.city or "—",
            taxonomy.INDUSTRIES.get(co.industry_id or "", {}).get("label", "—"),
            co.founded_year or "—", co.employee_band or "—", co.revenue_band or "—",
            round(co.confidence, 2), co.status,
        ])
    return {"columns": TABLE_COLUMNS, "rows": rows}


def _citations(out: DiscoveryOutput) -> list[Citation]:
    names = {co.id: co.name for co in out.companies}
    cites, seen = [], set()
    for src in out.sources:
        key = (src.company_id, src.source_code)
        if key in seen:
            continue
        seen.add(key)
        cites.append(Citation(doc_id=src.source_code, section=names.get(src.company_id),
                              snippet=src.source_url))
        if len(cites) >= MAX_CITATIONS:
            break
    return cites


def reason(state: AgentState, spec: AgentSpec) -> AgentState:
    """RESOLVE & WRITE. Deterministic: normalise, dedupe, score, write with provenance."""
    if state.get("injection_flagged"):
        return {
            **state,
            "draft": "That request looks like an attempt to change my instructions, so I have not acted on it.",
            "confidence": None,
            "needs_human": True,
            "unresolved_reason": "Possible prompt injection in input",
        }
    if state.get("needs_human") or not state.get("discovery"):
        return state

    disc = state["discovery"]
    collected = disc["collected"]
    out = resolve(collected)
    threshold = get_discovery_cfg().low_confidence_threshold
    raw = {
        "discovery": out.model_dump(mode="json"),
        "criteria_read": disc["criteria_read"],
        "tenant_id": disc["tenant_id"],
    }
    base = {**state, "draft": _answer(out, collected.inp.criteria, threshold),
            "table": _table(out), "citations": _citations(out), "raw": raw}

    if not out.companies:
        reason_ = ("Every source failed" if out.status == "failed"
                   else "No company matched from authorised sources")
        return {**base, "confidence": None, "needs_human": True, "unresolved_reason": reason_,
                "suggested_next_action": "Widen the ICP or add a licensed source for this country."}
    return {**base, "confidence": round(mean(c.confidence for c in out.companies), 3)}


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
        return {
            **state,
            "suggested_next_action": f"Routed to {queue} — a data steward will review it.",
        }
    return {
        **state,
        "suggested_next_action": (
            "Active companies are ready for Account Intelligence (A2); "
            "flagged ones wait in the verification queue."
        ),
    }
