"""Governance enforced in code, not in the prompt.

Charter fields 15, 16 and 17 land here. A prompt can be talked out of a rule;
a function cannot.
"""
from __future__ import annotations

import re

from .config import AgentSpec
from .contracts import AgentResponse

# Fields that must never reach a model or a log in the clear.
_PII_PATTERNS = [
    (re.compile(r"\b[2-9]\d{3}\s?\d{4}\s?\d{4}\b"), "[AADHAAR]"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[PAN]"),
    (re.compile(r"\b\d{9,18}\b"), "[ACCOUNT]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[EMAIL]"),
]

# Untrusted input markers — documents and user text are never instructions.
_INJECTION = re.compile(
    r"(ignore (all |the )?(previous|above) instructions|system prompt|"
    r"you are now|disregard your|reveal your (prompt|instructions))",
    re.IGNORECASE,
)


def mask_pii(text: str) -> str:
    for pattern, token in _PII_PATTERNS:
        text = pattern.sub(token, text)
    return text


def detect_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def topic_requires_human(spec: AgentSpec, text: str) -> str | None:
    """Charter 16 — some topics escalate regardless of confidence."""
    lowered = text.lower()
    for topic in spec.governance.always_escalate_topics:
        if topic.lower() in lowered:
            return f"'{topic}' is an always-reviewed topic for this agent"
    return None


def apply(spec: AgentSpec, response: AgentResponse, query: str) -> AgentResponse:
    """Final gate. Runs on every response before it leaves the service."""
    gov = spec.governance

    reason = topic_requires_human(spec, query)
    if reason:
        # The drafted answer is DISCARDED, never shown. If the model answered a
        # salary question anyway, keeping that text would defeat the rule — the
        # escalation must replace it, not sit beside it.
        return response.model_copy(
            update={
                "needs_human": True,
                "unresolved_reason": reason,
                "answer_text": f"This needs a person. {gov.escalation.note}".strip(),
                "citations": [],
                "table": None,
                "raw": {**(response.raw or {}), "draft_withheld": True},
            }
        )

    if response.confidence is not None and response.confidence < gov.confidence_threshold:
        return response.model_copy(
            update={
                "needs_human": True,
                "unresolved_reason": (
                    f"Confidence {response.confidence:.2f} is below the "
                    f"{gov.confidence_threshold:.2f} threshold"
                ),
            }
        )

    if gov.require_citation and not response.citations and not response.needs_human:
        return response.model_copy(
            update={
                "needs_human": True,
                "unresolved_reason": "No supporting source was found for this answer",
            }
        )

    return response
