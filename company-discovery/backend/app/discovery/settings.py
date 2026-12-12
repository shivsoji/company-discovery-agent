"""Discovery configuration: the `discovery:` block of agent.yaml + environment."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..config import _spec_path

BACKEND_DIR = Path(__file__).resolve().parents[2]


class SourceCfg(BaseModel):
    label: str
    tool: str | None
    source_type: str
    reliability: float = Field(ge=0, le=1)
    countries: list[str]

    def covers(self, country: str) -> bool:
        return "*" in self.countries or country in self.countries


class DedupeCfg(BaseModel):
    merge_at: float = 0.92
    review_from: float = 0.75


class DiscoveryCfg(BaseModel):
    version: str = "0.0.0"
    sandbox_tenant: str | None = None
    low_confidence_threshold: float = 0.6
    dedupe: DedupeCfg = DedupeCfg()
    sources: dict[str, SourceCfg]
    forbidden_sources: list[str] = Field(default_factory=list)
    licences: dict[str, list[str]] = Field(default_factory=dict)
    country_strategy: dict[str, list[str]] = Field(default_factory=dict)
    fetch_allowlist: list[str] = Field(default_factory=list)

    def source_by_tool(self, tool: str) -> tuple[str, SourceCfg] | None:
        for code, src in self.sources.items():
            if src.tool == tool:
                return code, src
        return None


class DiscoveryEnv(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"), extra="ignore"
    )

    companies_house_api_key: str = ""
    companies_house_base_url: str = "https://api.company-information.service.gov.uk"
    discovery_db_path: str = str(BACKEND_DIR / ".data" / "discovery.sqlite")
    discovery_tenant_id: str = ""


@lru_cache
def get_discovery_cfg() -> DiscoveryCfg:
    data: dict[str, Any] = yaml.safe_load(_spec_path().read_text())
    if "discovery" not in data:
        raise ValueError("agent.yaml has no discovery: block")
    return DiscoveryCfg.model_validate(data["discovery"])


@lru_cache
def get_discovery_env() -> DiscoveryEnv:
    return DiscoveryEnv()
