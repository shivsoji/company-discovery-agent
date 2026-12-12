"""Configuration: the `account:` block of agent.yaml + environment."""
from __future__ import annotations

import json
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..config import _spec_path, get_settings

BACKEND_DIR = Path(__file__).resolve().parents[2]


class DirectoryCfg(BaseModel):
    mode: str = "auto"                 # auto | a1_db | snapshot
    a1_db_path: str = ""
    snapshot: str = "app/account/fixtures/a1_snapshot.json"


class CrawlCfg(BaseModel):
    reuse_days: int = 7
    fetch_allowlist: list[str] = Field(default_factory=list)


class DepthCfg(BaseModel):
    chunks_per_section: int
    sentences_per_section: int
    max_llm_calls: int


class SectionCfg(BaseModel):
    key: str
    title: str
    cite_required: bool = True
    query: str = ""
    from_track: str | None = None


class GateCfg(BaseModel):
    min_citation_coverage: float = 0.8
    max_hallucination_rate: float = 0.02
    max_regenerations: int = 2
    support_threshold: float = 0.6


class ContactsCfg(BaseModel):
    authorised_sources: list[str]
    forbidden_sources: list[str] = Field(default_factory=list)
    target_roles: list[str]
    personal_email_domains: list[str]
    verification_cache_days: int = 30
    jurisdiction_rules: str = "config/jurisdiction_rules.yaml"


class TenantPolicy(BaseModel):
    allowed_model_tiers: list[str] = Field(default_factory=lambda: ["fast"])
    legitimate_interest_assessments: list[str] = Field(default_factory=list)


class RetryCfg(BaseModel):
    max_attempts: int = 2
    backoff_seconds: float = 0.5


class TrackCfg(BaseModel):
    tools: list[str] = Field(default_factory=list)
    reads: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    llm_purposes: list[str] = Field(default_factory=list)
    retries: RetryCfg = RetryCfg()


class AccountCfg(BaseModel):
    version: str
    sandbox_tenant: str | None = None
    prompt_version: str = "v1"
    company_directory: DirectoryCfg = DirectoryCfg()
    crawl: CrawlCfg = CrawlCfg()
    depth: dict[str, DepthCfg]
    report_sections: list[SectionCfg]
    eval_gate: GateCfg = GateCfg()
    contacts: ContactsCfg
    tenants: dict[str, TenantPolicy] = Field(default_factory=dict)
    tracks: dict[str, TrackCfg]

    def tenant(self, tenant_id: str) -> TenantPolicy:
        return self.tenants.get(tenant_id, TenantPolicy())

    def path(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else (BACKEND_DIR / p).resolve()


class AccountEnv(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BACKEND_DIR / ".env"), extra="ignore")

    account_db_path: str = str(BACKEND_DIR / ".data" / "account.sqlite")
    a1_db_path: str = ""                      # overrides account.company_directory.a1_db_path
    account_tenant_id: str = ""
    contacts_encryption_key: str = ""         # Fernet key (urlsafe base64, 32 bytes)
    contacts_hash_key: str = ""               # HMAC key for email hashes


@lru_cache
def get_account_cfg() -> AccountCfg:
    data: dict[str, Any] = yaml.safe_load(_spec_path().read_text())
    if "account" not in data:
        raise ValueError("agent.yaml has no account: block")
    return AccountCfg.model_validate(data["account"])


@lru_cache
def get_account_env() -> AccountEnv:
    return AccountEnv()


@lru_cache
def get_keys() -> tuple[str, str]:
    """(fernet_key, hmac_key). Live mode REQUIRES both from the environment.
    Offline sandbox: generated once into .data/dev_keys.json (gitignored)."""
    from cryptography.fernet import Fernet

    env = get_account_env()
    if env.contacts_encryption_key and env.contacts_hash_key:
        return env.contacts_encryption_key, env.contacts_hash_key
    if get_settings().agent_mode == "live":
        raise RuntimeError("CONTACTS_ENCRYPTION_KEY and CONTACTS_HASH_KEY must be set in live mode")
    path = BACKEND_DIR / ".data" / "dev_keys.json"
    if path.exists():
        keys = json.loads(path.read_text())
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        keys = {"fernet": Fernet.generate_key().decode(), "hmac": secrets.token_urlsafe(32)}
        path.write_text(json.dumps(keys))
        path.chmod(0o600)
    return keys["fernet"], keys["hmac"]
