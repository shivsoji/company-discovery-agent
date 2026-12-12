"""Model access — always through the gateway (foundation component F1).

Builders never hold a provider key. The gateway enforces per-builder budgets,
rate limits and the allowed-model list. In offline mode nothing is called at
all, so tests and Day-1 work run without any key.
"""
from __future__ import annotations

import json
from typing import Any

from .config import get_settings, get_spec


class OfflineModel:
    """Deterministic stub so the graph runs before a gateway key exists."""

    def __init__(self, tier: str) -> None:
        self.tier = tier

    def invoke(self, prompt: str, **_: Any) -> str:
        return json.dumps(
            {
                "answer_text": (
                    "[offline mode] The graph ran end to end and produced a structured "
                    "response. Set AGENT_MODE=live with a gateway key for real answers."
                ),
                "confidence": 0.75,
                "citations": [],
            }
        )


def get_model(tier: str = "reasoning"):
    """tier: 'reasoning' (judgement) or 'fast' (extraction/classification)."""
    settings = get_settings()
    spec = get_spec()
    model_name = spec.model.reasoning if tier == "reasoning" else spec.model.fast

    if settings.agent_mode == "offline" or not settings.gateway_api_key:
        return OfflineModel(tier)

    # Live: the gateway speaks the Anthropic API, so the standard client works.
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=model_name,
        max_tokens=spec.model.max_tokens,
        temperature=spec.model.temperature,
        anthropic_api_url=settings.gateway_base_url,
        anthropic_api_key=settings.gateway_api_key,
    )


def call_text(model: Any, prompt: str) -> str:
    """Uniform call for both the offline stub and a LangChain chat model."""
    if isinstance(model, OfflineModel):
        return model.invoke(prompt)
    result = model.invoke(prompt)
    content = getattr(result, "content", result)
    if isinstance(content, list):  # content blocks
        return "".join(b.get("text", "") for b in content if isinstance(b, dict))
    return str(content)
