"""Every test gets its own A2 database and keys; the A1 snapshot is always used."""
from __future__ import annotations

import secrets

import pytest
from cryptography.fernet import Fernet

from app.account import company_directory, settings
from app.account.contacts import jurisdiction
from app.tools import mocks

COMPANIES = {
    "brightforge": "Brightforge Precision Engineering Limited",
    "northwind": "Northwind Analytics Ltd",
    "kaveri": "Kaveri Infotech Solutions Private Limited",
    "sahyadri": "Sahyadri Auto Components Private Limited",
    "merlion": "Merlion Freight Pte. Ltd",
    "dune": "Dune Health Clinics FZ LLC",
    "tranquebar": "Tranquebar Logistics Private Limited",
}


def _clear():
    settings.get_account_env.cache_clear()
    settings.get_keys.cache_clear()
    settings.get_account_cfg.cache_clear()
    company_directory.get_directory.cache_clear()
    jurisdiction.rules.cache_clear()
    mocks.reset_flaky()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    db = str(tmp_path / "account.sqlite")
    monkeypatch.setenv("ACCOUNT_DB_PATH", db)
    monkeypatch.setenv("A1_DB_PATH", str(tmp_path / "no-a1.sqlite"))     # -> snapshot
    monkeypatch.setenv("CONTACTS_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("CONTACTS_HASH_KEY", secrets.token_hex(16))
    monkeypatch.setenv("AGENT_MODE", "offline")
    _clear()
    yield db
    _clear()


@pytest.fixture
def company():
    from app.account.company_directory import get_directory

    def _get(key: str):
        return get_directory().find("sandbox-tenant", COMPANIES[key])
    return _get


@pytest.fixture
def run():
    """run('brightforge', depth='standard', **ctx) -> (AccountOutput, registry, recorder)."""
    from app.account.orchestrator import run_account
    from app.account.schemas import AccountInput
    from app.config import get_spec
    from app.tools import get_registry

    def _run(key: str, depth: str = "standard", tenant: str = "sandbox-tenant", registry=None, **kw):
        from app.account.company_directory import get_directory

        co = get_directory().find("sandbox-tenant", COMPANIES[key])
        if tenant != "sandbox-tenant":
            co.tenant_id = tenant
        reg = registry or get_registry(get_spec())
        rec: list = []
        out = run_account(co, AccountInput(company_id=co.id, depth=depth, **kw), tenant, reg,
                          recorder=rec)
        return out, reg, rec
    return _run
