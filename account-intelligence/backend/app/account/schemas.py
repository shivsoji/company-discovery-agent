"""The A2 JSON contract (§4.4). One contract for the whole agent; comments say
which track reads or writes each part. contracts/*.schema.json is generated
from these models (python -m app.account.export_schema)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Depth = Literal["quick", "standard", "deep"]
TARGET_ROLES = ["ceo_md", "cio_cto", "cfo", "coo", "chro", "cdo", "head_it", "head_procurement",
                "head_operations", "head_supply_chain", "head_hr", "bu_head"]


# --- input (both tracks) ---------------------------------------------------------
class AccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: str = Field(min_length=1, description="must exist in A1 output with >= 1 source")
    depth: Depth = "standard"                                   # Track A
    target_roles: list[str] = Field(default_factory=lambda: list(TARGET_ROLES))   # Track B
    sources: list[str] = Field(                                 # Track B, authorised codes only
        default_factory=lambda: ["licensed_contact_api", "company_website"], min_length=1
    )


# --- Track A — Research ------------------------------------------------------------
class ProfileAttribute(BaseModel):
    value: str | int | None = None
    sources: list[str] = Field(default_factory=list, description="source URLs")
    citations: list[str] = Field(default_factory=list, description="chunk / fact ids")
    inferred: bool = False


PROFILE_ATTRIBUTES = [
    "overview", "year_established", "industry", "business_model", "products", "geography",
    "employees", "revenue_band", "developments", "expansion", "technology_ecosystem",
    "challenges", "dx_opportunities", "potential_investments",
]


class CompanyProfile(BaseModel):
    overview: ProfileAttribute
    year_established: ProfileAttribute
    industry: ProfileAttribute
    business_model: ProfileAttribute
    products: ProfileAttribute
    geography: ProfileAttribute
    employees: ProfileAttribute
    revenue_band: ProfileAttribute
    developments: ProfileAttribute
    expansion: ProfileAttribute
    technology_ecosystem: ProfileAttribute
    challenges: ProfileAttribute
    dx_opportunities: ProfileAttribute
    potential_investments: ProfileAttribute


class ReportSection(BaseModel):
    key: str
    title: str
    text: str
    citations: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    inferred_statements: list[str] = Field(default_factory=list)


class IntelligenceReport(BaseModel):
    version: int | None = None
    sections: list[ReportSection]
    confidence: float = Field(ge=0, le=1)
    prompt_version: str
    mode: Literal["offline-extractive", "live-llm"]
    generated_at: datetime


class SignalType(BaseModel):
    pass


class Signal(BaseModel):
    type: Literal["expansion", "hiring", "tech_adoption", "leadership_change", "erp_age"]
    summary: str
    source_url: str
    observed_at: str | None = None
    strength: float = Field(ge=0, le=1)
    citation: str


class HallucinationFlag(BaseModel):
    section: str
    sentence: str
    reason: str


class EvalResult(BaseModel):
    citation_coverage: float
    factual_sentences: int
    cited_sentences: int
    hallucination_flags: list[HallucinationFlag] = Field(default_factory=list)
    hallucination_rate: float
    pii_found: list[str] = Field(default_factory=list)
    passed: bool
    attempts: int = 1
    reasons: list[str] = Field(default_factory=list)


class CitationRef(BaseModel):
    kind: Literal["chunk", "fact", "contact_source"]
    url: str
    title: str | None = None
    snippet: str | None = None


class QuarantineFlag(BaseModel):
    url: str
    excerpt: str
    reason: str


class LLMUsage(BaseModel):
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class ResearchOutput(BaseModel):
    status: Literal["saved", "blocked", "failed"]
    version: int | None = None
    profile: CompanyProfile | None = None
    report: IntelligenceReport | None = None
    signals: list[Signal] = Field(default_factory=list)
    eval: EvalResult | None = None
    citations: dict[str, CitationRef] = Field(default_factory=dict)
    quarantined: list[QuarantineFlag] = Field(default_factory=list)
    llm: LLMUsage = LLMUsage()
    error: str | None = None


# --- Track B — Contacts ------------------------------------------------------------
EmailStatus = Literal["verified", "invalid", "risky", "unknown", "none"]
BlockReason = Literal["personal_email", "non_company_email", "private_phone", "suppressed",
                      "opted_out", "jurisdiction", "unverified_email", "no_business_email"]


class ContactSourceRef(BaseModel):
    source_code: str
    source_ref: str
    source_url: str
    collected_at: datetime


class Contact(BaseModel):
    id: str
    full_name: str
    title: str
    department: str
    seniority: str
    target_role: str | None
    title_confidence: float
    title_method: Literal["rules", "llm"]
    business_email_encrypted: str | None = None
    business_email_masked: str | None = None
    email_hash: str | None = None
    phone_masked: str | None = None
    jurisdiction: str
    email_status: EmailStatus
    consent_status: Literal["none", "granted", "opted_out"]
    lawful_basis: str | None
    contactable: bool
    contactable_reasons: list[str] = Field(default_factory=list)
    sources: list[ContactSourceRef]


class Verification(BaseModel):
    contact_id: str
    method: Literal["syntax", "mx", "provider", "cache"]
    result: str
    provider_ref: str | None = None
    verified_at: datetime


class Blocked(BaseModel):
    contact_id: str | None
    full_name: str
    title: str
    reason: BlockReason
    detail: str


class ContactsStats(BaseModel):
    discovered: int = 0
    non_target: int = 0
    rejected: int = 0
    verified: int = 0
    contactable: int = 0
    llm_title_calls: int = 0


class ContactsOutput(BaseModel):
    status: Literal["completed", "failed"]
    contacts: list[Contact] = Field(default_factory=list)
    verifications: list[Verification] = Field(default_factory=list)
    blocked: list[Blocked] = Field(default_factory=list)
    stats: ContactsStats = ContactsStats()
    error: str | None = None


# --- whole agent -------------------------------------------------------------------
class CompanyRef(BaseModel):
    id: str
    name: str
    domain: str | None
    country: str


class CrawlSummary(BaseModel):
    pages: int
    fetched: bool                 # False = reused the stored crawl
    fetch_calls: int


class AccountOutput(BaseModel):
    run_id: str
    company: CompanyRef
    depth: Depth
    crawl: CrawlSummary
    research: ResearchOutput
    contacts: ContactsOutput
    meta: dict[str, Any] = Field(default_factory=dict)
