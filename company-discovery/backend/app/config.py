"""Loads agent.yaml (the builder's file) and environment settings.

Builders edit agent.yaml. Nobody edits this.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ModelCfg(BaseModel):
    reasoning: str = "claude-sonnet-4-6"
    fast: str = "claude-haiku-4-5"
    max_tokens: int = 1024
    temperature: float = 0.0


class KnowledgeCfg(BaseModel):
    enabled: bool = False
    collection: str | None = None
    top_k: int = 4
    sources: list[str] = Field(default_factory=list)


class ToolCfg(BaseModel):
    name: str
    transport: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    description: str | None = None


class ToolsCfg(BaseModel):
    real: list[ToolCfg] = Field(default_factory=list)
    mocked: list[ToolCfg] = Field(default_factory=list)


class EscalationCfg(BaseModel):
    label: str = "Sent for human review"
    note: str = ""
    queue: str = "default"


class GovernanceCfg(BaseModel):
    confidence_threshold: float = 0.70
    require_citation: bool = False
    always_escalate_topics: list[str] = Field(default_factory=list)
    escalation: EscalationCfg = EscalationCfg()


class SuccessMetric(BaseModel):
    description: str = ""
    target: float = 0.8


class AgentSpec(BaseModel):
    """Typed view of agent.yaml."""
    name: str
    catalogue_ref: str = ""
    archetype: Literal[
        "Extractor", "Validator", "Advisor", "Sentinel", "Copilot", "Orchestrator"
    ] = "Advisor"
    tagline: str = ""
    autonomy: Literal["Suggest", "Approve-to-Act"] = "Suggest"
    risk: Literal["Low", "Medium", "High"] = "Medium"
    surface: Literal["chat", "dashboard"] = "chat"
    success_metric: SuccessMetric = SuccessMetric()
    model: ModelCfg = ModelCfg()
    knowledge: KnowledgeCfg = KnowledgeCfg()
    tools: ToolsCfg = ToolsCfg()
    governance: GovernanceCfg = GovernanceCfg()
    out_of_scope: list[str] = Field(default_factory=list)
    suggested_prompts: list[str] = Field(default_factory=list)
    renderers: list[str] = Field(default_factory=lambda: ["answer"])
    data_notice: str = ""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gateway_base_url: str = ""
    gateway_api_key: str = ""
    langfuse_host: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    pgvector_dsn: str = ""
    agent_mode: Literal["offline", "live"] = "offline"
    port: int = 8080


def _spec_path() -> Path:
    env = os.getenv("AGENT_CONFIG_PATH")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "agent.yaml"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("agent.yaml not found — set AGENT_CONFIG_PATH")


@lru_cache
def get_spec() -> AgentSpec:
    data: dict[str, Any] = yaml.safe_load(_spec_path().read_text())
    return AgentSpec.model_validate(data)


@lru_cache
def get_settings() -> Settings:
    return Settings()
