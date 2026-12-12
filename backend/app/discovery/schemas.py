"""JSON contract for the Company Discovery Agent (§3.4).

These Pydantic models ARE the contract. contracts/*.schema.json is generated
from them (python -m app.discovery.export_schema) and checked in CI, so A2 and
A4 can build against a file that cannot drift from the code.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import taxonomy

MIN_YEAR = 1800
MAX_YEAR = date.today().year  # contract: 1800–2026 at time of writing

EmployeeBand = Literal["1-10", "11-50", "51-200", "201-500", "501-1000", "1001-5000", "5001+"]
RevenueBand = Literal["<1M", "1M-10M", "10M-50M", "50M-250M", "250M+"]
SourceType = Literal["registry", "licensed", "annual_report", "website", "directory"]
CompanyStatus = Literal["active", "pending_verification", "verified"]
VerificationStatus = Literal["registry_confirmed", "unverified", "verified"]
JobStatus = Literal["queued", "running", "completed", "partial", "failed"]


# --- Input ---------------------------------------------------------------------
class ICPCriteria(BaseModel):
    """The Ideal Customer Profile as entered on GO-02."""

    model_config = ConfigDict(extra="forbid")

    countries: list[str] = Field(min_length=1, description="ISO 3166-1 alpha-2")
    states_or_cities: list[str] = Field(default_factory=list)
    industries: list[str] = Field(default_factory=list, description="industry ids")
    founded_before: int | None = Field(default=None, description="exclusive")
    founded_after: int | None = Field(default=None, description="exclusive")
    employee_bands: list[EmployeeBand] = Field(default_factory=list)
    revenue_bands: list[RevenueBand] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)

    @field_validator("countries")
    @classmethod
    def _countries(cls, value: list[str]) -> list[str]:
        out = []
        for raw in value:
            iso = taxonomy.country_iso(raw)
            if not iso:
                raise ValueError(f"unknown country '{raw}'")
            if iso not in out:
                out.append(iso)
        return out

    @field_validator("industries")
    @classmethod
    def _industries(cls, value: list[str]) -> list[str]:
        out = []
        for raw in value:
            ind = taxonomy.industry_id(raw)
            if not ind:
                raise ValueError(f"unknown industry '{raw}'")
            if ind not in out:
                out.append(ind)
        return out

    @field_validator("founded_before", "founded_after")
    @classmethod
    def _year(cls, value: int | None) -> int | None:
        if value is not None and not (MIN_YEAR <= value <= MAX_YEAR):
            raise ValueError(f"year {value} is outside {MIN_YEAR}–{MAX_YEAR}")
        return value

    @model_validator(mode="after")
    def _range(self) -> ICPCriteria:
        if (
            self.founded_after is not None
            and self.founded_before is not None
            and self.founded_after >= self.founded_before
        ):
            raise ValueError(
                f"founded_after ({self.founded_after}) must be earlier than "
                f"founded_before ({self.founded_before})"
            )
        return self


class DiscoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criteria: ICPCriteria
    sources: list[str] = Field(min_length=1, description="connector codes, licence-checked")
    max_results: int = Field(default=500, ge=1, le=500)
    idempotency_key: str = Field(min_length=8, max_length=128)


# --- Output --------------------------------------------------------------------
class Company(BaseModel):
    id: str
    name: str
    domain: str | None = None
    country: str
    city: str | None = None
    industry_id: str | None = None
    founded_year: int | None = None
    employee_band: EmployeeBand | None = None
    revenue_band: RevenueBand | None = None
    website: str | None = None
    registry_id: str | None = None
    confidence: float = Field(ge=0, le=1)
    status: CompanyStatus


class CompanySource(BaseModel):
    company_id: str
    source_code: str
    source_type: SourceType
    source_ref: str
    source_url: str
    collected_at: datetime
    confidence: float = Field(ge=0, le=1, description="source reliability")
    verification_status: VerificationStatus
    fields: list[str] = Field(description="company fields this source supplied")
    synthetic: bool = False


class ReviewItem(BaseModel):
    """A pair the deduper would not decide alone (similarity 0.75–0.92)."""
    left: str
    right: str
    country: str
    similarity: float
    reason: str


class DiscoveryStats(BaseModel):
    found: int = 0                 # raw records returned by connectors
    deduplicated: int = 0          # records folded into another record or an existing company
    written: int = 0               # NEW company rows
    merged_into_existing: int = 0  # matched a company already in the database
    flagged_low_confidence: int = 0
    sent_to_review: int = 0
    excluded_by_criteria: int = 0
    errors_by_source: dict[str, str] = Field(default_factory=dict)


class DiscoveryOutput(BaseModel):
    job_id: str
    idempotency_key: str
    status: JobStatus
    replayed: bool = False
    plan: dict[str, list[str]]
    companies: list[Company]
    sources: list[CompanySource]
    review_queue: list[ReviewItem] = Field(default_factory=list)
    stats: DiscoveryStats


# --- Connector record (internal) -------------------------------------------------
class RawRecord(BaseModel):
    """What every connector returns. Values are as the source states them;
    the normaliser does the cleaning. Absent fields stay absent."""

    model_config = ConfigDict(extra="forbid")

    source_code: str
    source_ref: str
    source_url: str
    collected_at: datetime
    synthetic: bool = False
    fields: dict[str, Any]
