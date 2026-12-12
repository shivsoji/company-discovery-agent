"""Graph assembly.

The archetype in agent.yaml selects the graph shape. All shapes share the same
first node (guard) and last two nodes (decide, finalize) — governance is not
optional and is not archetype-specific.

    Advisor / Copilot   guard -> profile -> retrieve -> reason -> decide -> finalize
    Extractor/Validator guard -> profile -> reason   -> decide -> finalize
    Sentinel            guard -> profile -> retrieve -> reason -> decide -> finalize

If your agent needs a shape that isn't here, raise it at the Friday review —
a new archetype shape belongs in the template for everyone, not in your fork.
"""
from __future__ import annotations

import time
from functools import partial
from typing import Any

from langgraph.graph import END, START, StateGraph

from ..config import AgentSpec, get_spec
from ..contracts import AgentRequest, AgentResponse, ResultTable
from ..guardrails import apply as apply_guardrails
from ..observability import trace
from ..tools import get_registry
from . import nodes
from .state import AgentState

_RETRIEVING_ARCHETYPES = {"Advisor", "Copilot", "Sentinel", "Orchestrator"}


def build_graph(spec: AgentSpec | None = None, tools: Any = None):
    spec = spec or get_spec()
    tools = tools or get_registry(spec)

    graph = StateGraph(AgentState)
    graph.add_node("guard", partial(nodes.guard_input, spec=spec))
    graph.add_node("profile", partial(nodes.fetch_profile, spec=spec, tools=tools))
    graph.add_node("reason", partial(nodes.reason, spec=spec))
    graph.add_node("decide", partial(nodes.decide, spec=spec))
    graph.add_node("finalize", partial(nodes.finalize, spec=spec))

    graph.add_edge(START, "guard")
    graph.add_edge("guard", "profile")

    if spec.archetype in _RETRIEVING_ARCHETYPES and spec.knowledge.enabled:
        graph.add_node("retrieve", partial(nodes.retrieve, spec=spec))
        graph.add_edge("profile", "retrieve")
        graph.add_edge("retrieve", "reason")
    else:
        graph.add_edge("profile", "reason")

    graph.add_edge("reason", "decide")
    graph.add_edge("decide", "finalize")
    graph.add_edge("finalize", END)

    return graph.compile()


def run_agent(request: AgentRequest, spec: AgentSpec | None = None) -> AgentResponse:
    """Single entry point used by the API and the eval harness alike."""
    spec = spec or get_spec()
    tools = get_registry(spec)
    app = build_graph(spec, tools)

    started = time.perf_counter()
    with trace("agent.invoke", agent=spec.name, archetype=spec.archetype) as trace_id:
        final: AgentState = app.invoke(
            {
                "query": request.query,
                "employee_id": request.employee_id,
                "context": request.context,
            }
        )
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    table = final.get("table")
    response = AgentResponse(
        answer_text=final.get("draft", ""),
        citations=final.get("citations", []),
        confidence=final.get("confidence"),
        needs_human=bool(final.get("needs_human")),
        unresolved_reason=final.get("unresolved_reason"),
        suggested_next_action=final.get("suggested_next_action"),
        table=ResultTable(**table) if table else None,
        raw={
            **(final.get("raw") or {}),
            "latency_ms": latency_ms,
            "tool_success_rate": tools.success_rate,
            "tools_called": [c.name for c in tools.calls],
        },
        trace_id=trace_id,
    )
    return apply_guardrails(spec, response, request.query)
