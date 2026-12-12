"""Cross-track tests (§4.5): one crawl, section 7 from Track B, and the two tracks
cannot reach each other's tools or tables — checked statically AND at runtime."""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app.account.permissions import ScopedStore, ScopedTools, TrackPermissionError
from app.account.settings import get_account_cfg
from app.config import get_spec
from app.tools import get_registry

ACCOUNT = Path(__file__).resolve().parents[1] / "app" / "account"
RESEARCH_TABLES = {"chunks", "company_intelligence", "company_signals", "research_runs"}
CONTACT_TABLES = {"contacts", "contact_sources", "contact_verifications", "consent_records",
                  "suppression_list", "scheduled_messages"}


def test_crawl_is_fetched_once_per_company_and_shared(run):
    out, reg, _ = run("brightforge")
    assert sum(c.name == "website-crawler" for c in reg.calls) == 1
    assert out.crawl.fetched and out.crawl.pages == 7
    again, reg2, _ = run("brightforge")
    assert sum(c.name == "website-crawler" for c in reg2.calls) == 0
    assert not again.crawl.fetched and again.crawl.pages == 7


def test_section_7_is_built_from_track_b(run):
    out, _, _ = run("kaveri")
    s7 = next(s for s in out.research.report.sections if s.key == "decision_makers")
    for c in out.contacts.contacts:
        assert c.full_name in s7.text
    assert all(cid.startswith("cs.") for cid in s7.citations)
    assert all(out.research.citations[cid].kind == "contact_source" for cid in s7.citations)


def test_tracks_run_as_separate_parallel_nodes():
    from app.account.orchestrator import build_subgraph

    g = build_subgraph(get_registry(get_spec()), get_account_cfg()).get_graph()
    nodes = set(g.nodes)
    assert {"research", "contacts", "join"} <= nodes
    edges = {(e.source, e.target) for e in g.edges}
    assert ("__start__", "research") in edges and ("__start__", "contacts") in edges
    assert ("research", "join") in edges and ("contacts", "join") in edges


# --- static checks ------------------------------------------------------------------------------
def test_track_permissions_are_disjoint_and_no_send_tool_exists():
    tracks = get_account_cfg().tracks
    research, contacts = tracks["research"], tracks["contacts"]
    assert not set(research.writes) & set(contacts.writes)
    assert not set(research.writes) & CONTACT_TABLES
    assert not set(contacts.writes) & RESEARCH_TABLES
    assert research.tools == [] and "website-crawler" not in contacts.tools
    spec = get_spec()
    every_tool = [t.name for t in spec.tools.real + spec.tools.mocked]
    for name in every_tool:
        assert not re.search(r"send|deliver|schedule|outreach|smtp|post", name), name


def _imports(path: Path) -> set[str]:
    mods = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            mods.add(("." * node.level) + (node.module or ""))
        elif isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
    return mods


@pytest.mark.parametrize("track,other", [("research", "contacts"), ("contacts", "research")])
def test_track_code_never_imports_the_other_track(track, other):
    for path in (ACCOUNT / track).glob("*.py"):
        for mod in _imports(path):
            assert other not in mod.split("."), f"{path.name} imports {mod}"


@pytest.mark.parametrize("track,forbidden", [("research", CONTACT_TABLES), ("contacts", RESEARCH_TABLES)])
def test_track_code_never_writes_the_other_tracks_tables(track, forbidden):
    pattern = re.compile(r"\.(insert|update|delete)\(\s*\"(\w+)\"")
    for path in (ACCOUNT / track).glob("*.py"):
        for _, table in pattern.findall(path.read_text()):
            assert table not in forbidden, f"{path.name} writes {table}"


# --- runtime checks ------------------------------------------------------------------------------
def test_scoped_store_refuses_cross_track_writes():
    from app.account.orchestrator import get_store

    cfg = get_account_cfg().tracks
    research = ScopedStore(get_store(), "sandbox-tenant", "research", cfg["research"])
    contacts = ScopedStore(get_store(), "sandbox-tenant", "contacts", cfg["contacts"])
    with pytest.raises(TrackPermissionError):
        research.insert("contacts", {"id": "x"})
    with pytest.raises(TrackPermissionError):
        research.select("contacts")
    with pytest.raises(TrackPermissionError):
        contacts.insert("company_intelligence", {"version": 1})
    with pytest.raises(TrackPermissionError):
        contacts.insert("consent_records", {"email_hash": "h"})


def test_scoped_tools_refuse_tools_outside_the_track():
    cfg = get_account_cfg().tracks
    reg = get_registry(get_spec())
    with pytest.raises(TrackPermissionError):
        ScopedTools(reg, "research", cfg["research"]).call("licensed-contact-api", domain="x.example")
    with pytest.raises(TrackPermissionError):
        ScopedTools(reg, "contacts", cfg["contacts"]).call("website-crawler", domain="x.example")


def test_one_track_failing_does_not_sink_the_other(run, monkeypatch):
    from app.tools import mocks

    def down(**_):
        raise RuntimeError("licensed contact API temporarily unavailable (503)")
    monkeypatch.setitem(mocks.MOCK_TOOLS, "licensed-contact-api", down)
    out, reg, _ = run("brightforge")
    assert out.contacts.status == "failed" and "503" in out.contacts.error
    assert out.research.status == "saved"
    s7 = next(s for s in out.research.report.sections if s.key == "decision_makers")
    assert "did not complete" in s7.text
    # tool-level retry (2) x node-level RetryPolicy (2)
    assert sum(c.name == "licensed-contact-api" for c in reg.calls) == 4


def test_tenant_isolation(run):
    from app.account.company_directory import CompanyNotFound, get_directory
    from app.account.orchestrator import get_store

    out, _, _ = run("brightforge")
    store = get_store()
    for table in ("crawl_pages", "chunks", "company_intelligence", "contacts", "contact_sources"):
        assert store.select(table, "sandbox-tenant")
        assert store.select(table, "tenant-b") == []
    with pytest.raises(CompanyNotFound):
        get_directory().get("tenant-b", out.company.id)
