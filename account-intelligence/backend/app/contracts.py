"""Output contracts. These mirror frontend/lib/types.ts exactly.

Charter fields 9 and 10 become these models. If you change a field here,
change it there too — the Friday review checks that they match.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Archetype = Literal["Extractor", "Validator", "Advisor", "Sentinel", "Copilot", "Orchestrator"]


class Citation(BaseModel):
    doc_id: str
    section: str | None = None
    snippet: str | None = None


class AgentRequest(BaseModel):
    """Charter 9 — inputs."""
    query: str = Field(min_length=1, max_length=4000)
    employee_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class ResultTable(BaseModel):
    columns: list[str]
    rows: list[list[str | int | float]]


class AgentResponse(BaseModel):
    """Charter 10 — the standard envelope every programme agent returns."""
    answer_text: str
    citations: list[Citation] = Field(default_factory=list)
    confidence: float | None = None
    needs_human: bool = False
    suggested_next_action: str | None = None
    unresolved_reason: str | None = None
    table: ResultTable | None = None
    raw: dict[str, Any] | None = None
    trace_id: str | None = None
