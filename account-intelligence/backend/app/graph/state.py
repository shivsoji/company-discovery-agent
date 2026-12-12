"""Graph state. Explicit, typed, inspectable — this is why we use LangGraph
rather than a framework that hides the control flow."""
from __future__ import annotations

from typing import Any, TypedDict

from ..contracts import Citation


class AgentState(TypedDict, total=False):
    # input
    query: str
    employee_id: str | None
    context: dict[str, Any]

    # working
    safe_query: str
    injection_flagged: bool
    profile: dict[str, Any]
    retrieved: list[dict[str, Any]]
    citations: list[Citation]
    draft: str
    confidence: float
    table: dict[str, Any] | None
    raw: dict[str, Any] | None
    account: dict[str, Any]            # Account Intelligence: prepared run between nodes

    # routing
    needs_human: bool
    unresolved_reason: str | None
    suggested_next_action: str | None
