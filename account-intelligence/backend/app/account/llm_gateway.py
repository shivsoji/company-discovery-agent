"""Every model call in A2 goes through here (§4.1, §4.5).

  * purpose allow-list per track (agent.yaml account.tracks.*.llm_purposes)
  * tenant model-tier policy: a tier the tenant may not use is downgraded to 'fast'
  * a call budget per run, from the depth setting (the AI-credit budget)
  * a RECORDER: every prompt is kept for the run so tests can prove that no
    Track B prompt carries a name, email address or phone number
  * a PII guard: a Track B prompt containing an email/phone or a known person's
    name is refused before it leaves the process
Offline (AGENT_MODE=offline or no gateway key) nothing leaves the process: a
deterministic offline handler answers per purpose.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..llm import OfflineModel, call_text, get_model
from .redaction import EMAIL_RE, PHONE_RE
from .schemas import LLMUsage


class BudgetExceeded(RuntimeError):
    pass


class PromptPolicyError(PermissionError):
    pass


@dataclass
class PromptRecord:
    track: str
    purpose: str
    tier: str
    prompt: str
    response: str


@dataclass
class LLMGateway:
    track: str
    purposes: list[str]
    allowed_tiers: list[str]
    max_calls: int
    forbidden_terms: list[str] = field(default_factory=list)   # e.g. contact names for Track B
    offline_handlers: dict[str, Callable[[str], str]] = field(default_factory=dict)
    records: list[PromptRecord] = field(default_factory=list)
    usage: LLMUsage = field(default_factory=LLMUsage)

    @property
    def live(self) -> bool:
        return not isinstance(get_model("fast"), OfflineModel)

    def _check_prompt(self, prompt: str) -> None:
        if self.track != "contacts":
            return
        if EMAIL_RE.search(prompt) or PHONE_RE.search(prompt):
            raise PromptPolicyError("Track B prompt contains an email address or phone number")
        lowered = prompt.lower()
        for term in self.forbidden_terms:
            if term and term.lower() in lowered:
                raise PromptPolicyError("Track B prompt contains a person's name")

    def call(self, purpose: str, prompt: str, tier: str = "fast") -> str:
        if purpose not in self.purposes:
            raise PromptPolicyError(f"track '{self.track}' may not make '{purpose}' calls")
        if self.usage.calls >= self.max_calls:
            raise BudgetExceeded(f"LLM call budget of {self.max_calls} reached for this run")
        if tier not in self.allowed_tiers:
            tier = "fast"
        self._check_prompt(prompt)
        if self.live:
            response = call_text(get_model(tier), prompt)
        else:
            handler = self.offline_handlers.get(purpose)
            response = handler(prompt) if handler else json.dumps({"offline": True})
        self.usage.calls += 1
        self.usage.input_tokens += len(prompt) // 4
        self.usage.output_tokens += len(response) // 4
        self.records.append(PromptRecord(self.track, purpose, tier, prompt, response))
        return response


def parse_json(text: str) -> Any:
    """Models sometimes wrap JSON in prose or fences; take the first object/array."""
    m = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
    if not m:
        raise ValueError("no JSON in model output")
    return json.loads(m.group(1))
