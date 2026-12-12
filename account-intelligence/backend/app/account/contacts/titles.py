"""Job title -> (department, seniority, target role).

1. Rules: ordered regexes, first match wins. Explainable and fast; most titles end here.
2. LLM fallback for titles no rule matches. The model receives the TITLE ONLY: never a
   name, email or phone (llm_gateway refuses such prompts, and a test proves it).
Offline, the fallback is a deterministic keyword-overlap classifier standing in for the
model, so the code path (and the prompt recorder) is exercised in CI.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from ..llm_gateway import LLMGateway, parse_json

# (role, department, seniority, pattern). Order matters: specific before generic.
RULES: list[tuple[str | None, str, str, str]] = [
    (None, "other", "staff", r"\b(assistant|executive assistant|ea|pa|secretary|intern|trainee|"
                             r"former|ex-|retired|advisor to|deputy assistant)\b"),
    ("cdo", "digital", "c_level", r"\b(chief digital officer|cdo|chief data officer)\b"),
    ("cio_cto", "technology", "c_level", r"\b(chief information officer|chief technology officer|cio|"
                                          r"cto|chief information and technology officer)\b"),
    ("cfo", "finance", "c_level", r"\b(chief financial officer|cfo|finance director|"
                                   r"director of finance|group finance director)\b"),
    ("coo", "operations", "c_level", r"\b(chief operating officer|coo|operations director)\b"),
    ("chro", "hr", "c_level", r"\b(chief human resources officer|chro|chief people officer|"
                               r"hr director|people director)\b"),
    ("ceo_md", "executive", "c_level", r"\b(chief executive officer|ceo|managing director|md|"
                                        r"founder (and|&) ceo|(?<!vice )president|country manager)\b"),
    ("head_it", "technology", "head", r"\b(head of (it|technology|information technology|"
                                       r"infrastructure)|it director|it manager|vp,? (it|engineering)|"
                                       r"director of (it|engineering)|head of engineering)\b"),
    ("head_procurement", "procurement", "head", r"\b(head of (procurement|purchasing|sourcing)|"
                                                 r"procurement (director|manager|head)|"
                                                 r"purchasing (director|manager)|chief procurement officer)\b"),
    ("head_supply_chain", "supply_chain", "head", r"\b(head of (supply chain|logistics)|"
                                                   r"supply chain (director|manager|head)|"
                                                   r"logistics director)\b"),
    ("head_operations", "operations", "head", r"\b(head of operations|operations (manager|head)|"
                                               r"plant head|plant manager|factory manager|"
                                               r"general manager,? operations|(vp|vice president),? operations|"
                                               r"director of operations)\b"),
    ("head_hr", "hr", "head", r"\b(head of (hr|human resources|people|talent)|hr manager|"
                               r"human resources manager|talent acquisition head)\b"),
    ("bu_head", "business_unit", "head", r"\b(general manager|business unit head|head of .*business|"
                                          r"divisional director|vp,? .*business|managing partner)\b"),
]
_COMPILED = [(r, d, s, re.compile(p, re.IGNORECASE)) for r, d, s, p in RULES]

# Offline stand-in for the model: role keywords (weaker than rules, so confidence is lower).
_FALLBACK = {
    "head_it": ["it", "technology", "systems", "infrastructure", "engineering", "digital", "data", "platform"],
    "head_operations": ["operations", "plant", "production", "factory", "manufacturing", "delivery"],
    "head_supply_chain": ["supply", "logistics", "warehouse", "distribution", "freight"],
    "head_procurement": ["procurement", "purchasing", "sourcing", "buyer", "vendor"],
    "head_hr": ["people", "talent", "hr", "human", "workforce", "culture"],
    "cfo": ["finance", "financial", "treasury", "accounts", "controller"],
}
_SENIOR = re.compile(r"\b(head|director|chief|vp|vice president|lead|principal|manager)\b", re.I)
_TOP = re.compile(r"\b(head|director|chief|vp|vice president)\b", re.I)


@dataclass
class TitleResult:
    department: str
    seniority: str
    target_role: str | None
    confidence: float
    method: str              # rules | llm


def classify_rules(title: str) -> TitleResult | None:
    for role, dept, seniority, pat in _COMPILED:
        if pat.search(title):
            return TitleResult(dept, seniority, role, 0.95 if role else 0.9, "rules")
    return None


def offline_title_model(prompt: str) -> str:
    """Deterministic 'model' for offline runs. Sees only the prompt (title only)."""
    title = prompt.rsplit("Title:", 1)[-1].strip().lower()
    words = set(re.findall(r"[a-z]+", title))
    best, score = None, 0
    for role, kws in _FALLBACK.items():
        hit = len(words & set(kws))
        if hit > score:
            best, score = role, hit
    senior = bool(_TOP.search(title))
    role = best if (best and senior) else None
    dept = {"head_it": "technology", "head_operations": "operations", "head_supply_chain": "supply_chain",
            "head_procurement": "procurement", "head_hr": "hr", "cfo": "finance"}.get(best or "", "other")
    seniority = "head" if senior else ("manager" if _SENIOR.search(title) else "staff")
    return json.dumps({"department": dept, "seniority": seniority, "target_role": role,
                       "confidence": 0.7 if role else 0.6})


PROMPT = """Classify this job title for B2B account planning.
Return JSON only: {{"department": str, "seniority": "c_level"|"head"|"manager"|"staff",
"target_role": one of {roles} or null, "confidence": 0-1}}.
Only senior decision-makers get a target_role.
Title: {title}"""


def classify(title: str, gateway: LLMGateway, roles: list[str]) -> TitleResult:
    hit = classify_rules(title)
    if hit:
        return hit
    data = parse_json(gateway.call("contacts.title", PROMPT.format(roles=roles, title=title)))
    role = data.get("target_role")
    return TitleResult(
        department=str(data.get("department") or "other"),
        seniority=str(data.get("seniority") or "staff"),
        target_role=role if role in roles else None,
        confidence=float(data.get("confidence") or 0.5),
        method="llm",
    )
