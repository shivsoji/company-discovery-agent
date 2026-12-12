"""Company Discovery tests — §3.8 acceptance criteria, one section each.

  contract · normaliser · dedupe · confidence · licence guard · ICP validation
  provenance completeness · idempotency · tenant isolation · verified data
  partial results · Companies House client · MCP server · end-to-end graph
"""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from app.config import get_spec
from app.contracts import AgentRequest
from app.discovery import planner, query_parser
from app.discovery.confidence import SourceValues, merge
from app.discovery.connectors.companies_house import (
    CompaniesHouseClient,
    CompaniesHouseFixture,
    RateLimiter,
    build_params,
    map_item,
)
from app.discovery.dedupe import Simple, cluster, decide, similarity
from app.discovery.normalise import clean_domain, clean_name, name_key, normalise
from app.discovery.runner import collect, make_idempotency_key, open_store, run_discovery
from app.discovery.schemas import DiscoveryInput, ICPCriteria, RawRecord
from app.discovery.settings import get_discovery_cfg
from app.discovery.store import TenantStore, connect
from app.graph import run_agent
from app.tools import get_registry

CFG = get_discovery_cfg()
TENANT = "sandbox-tenant"
NOW = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
# Fixed job ids for tests (named without "key" so secret scanners don't mistake them for credentials).
JOB_A, JOB_B, JOB_C = "test-job-0001", "test-job-0002", "test-job-0003"
VERIFY_1, VERIFY_2 = "verify-job-0001", "verify-job-0002"


def _input(criteria: dict, sources: list[str] | None = None, max_results: int = 500,
           key: str | None = None, tenant: str = TENANT) -> DiscoveryInput:
    icp = ICPCriteria.model_validate(criteria)
    plan = planner.plan(CFG, tenant, icp.countries, sources)
    srcs = sources or planner.sources_in(plan)
    return DiscoveryInput(
        criteria=icp, sources=srcs, max_results=max_results,
        idempotency_key=key or make_idempotency_key(tenant, icp, srcs, max_results, CFG.version),
    )


def _registry_call():
    return get_registry(get_spec()).call


def _fake_tool(records_by_tool: dict[str, list[RawRecord]], failing: set[str] = frozenset()):
    def call(name, **_):
        if name in failing:
            return SimpleNamespace(ok=False, result=None, error=f"{name} timed out")
        recs = records_by_tool.get(name, [])
        return SimpleNamespace(ok=True, result={"records": [r.model_dump(mode="json") for r in recs]},
                               error=None)
    return call


def _rec(source: str, ref: str, **fields) -> RawRecord:
    return RawRecord(source_code=source, source_ref=ref, source_url=f"https://x.sandbox.example/{ref}",
                     collected_at=NOW, synthetic=True, fields=fields)


# --- contract ---------------------------------------------------------------------
class TestContract:
    def test_valid_icp(self):
        icp = ICPCriteria(countries=["uk", "India"], industries=["fintech"], founded_after=1990,
                          founded_before=2010, employee_bands=["51-200"])
        assert icp.countries == ["GB", "IN"]
        assert icp.industries == ["financial_services"]

    @pytest.mark.parametrize("bad", [
        {"countries": []},
        {"countries": ["Atlantis"]},
        {"countries": ["GB"], "industries": ["basket weaving"]},
        {"countries": ["GB"], "founded_after": 2020, "founded_before": 2010},
        {"countries": ["GB"], "founded_after": 2010, "founded_before": 2010},
        {"countries": ["GB"], "founded_before": 1799},
        {"countries": ["GB"], "founded_after": 2999},
        {"countries": ["GB"], "employee_bands": ["lots"]},
        {"countries": ["GB"], "unexpected": 1},
    ])
    def test_invalid_icp_is_rejected(self, bad):
        with pytest.raises(ValidationError):
            ICPCriteria.model_validate(bad)

    @pytest.mark.parametrize("max_results", [0, 501, -1])
    def test_max_results_bounds(self, max_results):
        with pytest.raises(ValidationError):
            DiscoveryInput(criteria=ICPCriteria(countries=["GB"]), sources=["companies_house"],
                           max_results=max_results, idempotency_key=JOB_C)

    def test_at_least_one_source(self):
        with pytest.raises(ValidationError):
            DiscoveryInput(criteria=ICPCriteria(countries=["GB"]), sources=[],
                           idempotency_key=JOB_C)

    def test_output_validates_against_schema(self):
        out = run_discovery(_input({"countries": ["SG"]}), TENANT, _registry_call())
        assert type(out).model_validate(out.model_dump(mode="json")) == out

    def test_committed_json_schema_is_current(self):
        from app.discovery import export_schema
        for name, text in export_schema.render().items():
            assert (export_schema.OUT_DIR / name).read_text() == text, (
                f"{name} is stale: run python -m app.discovery.export_schema"
            )


# --- normaliser -------------------------------------------------------------------
class TestNormaliser:
    @pytest.mark.parametrize("raw,expected", [
        ("HTTPS://www.Example.co.uk/about?x=1", "example.co.uk"),
        ("www.brightforge-precision.example", "brightforge-precision.example"),
        ("kestrel-logistics.example", "kestrel-logistics.example"),
        ("http://sub.domain.example:8080/", "sub.domain.example"),
        ("not a domain", None),
        ("", None),
        (None, None),
    ])
    def test_clean_domain(self, raw, expected):
        assert clean_domain(raw) == expected

    @pytest.mark.parametrize("a,b", [
        ("ASHBY & LOWE RETAIL LIMITED", "Ashby and Lowe Retail Ltd"),
        ("MERLION FREIGHT PTE. LTD.", "Merlion Freight Pte Ltd"),
        ("Dune Health Clinics FZ-LLC", "Dune Health Clinics FZ LLC"),
        ("The Kaveri Infotech Solutions Private Limited", "Kaveri Infotech Solutions Pvt. Ltd."),
    ])
    def test_name_key_ignores_legal_form_and_punctuation(self, a, b):
        assert name_key(a) == name_key(b)

    def test_name_key_keeps_distinguishing_words(self):
        assert name_key("Kaveri Infotech Solutions Pvt Ltd") != name_key("Kaveri Infotech Services Pvt Ltd")

    def test_all_caps_names_are_title_cased_with_acronyms(self):
        assert clean_name("ARAVALLI IT SERVICES PRIVATE LIMITED") == "Aravalli IT Services Private Limited"
        assert clean_name("Northwind Analytics Ltd") == "Northwind Analytics Ltd"

    def test_missing_fields_are_never_guessed(self):
        rec = normalise(_rec("companies_house", "1", name="ACME LTD", country="GB",
                             date_of_creation="1990-01-01"), CFG.sources["companies_house"])
        assert rec is not None
        assert set(rec.values) == {"name", "country", "founded_year"}

    def test_record_without_country_is_dropped(self):
        assert normalise(_rec("licensed_data", "1", name="Acme"), CFG.sources["licensed_data"]) is None

    def test_city_aliases_and_country_iso(self):
        rec = normalise(_rec("licensed_data", "1", name="Acme", country="India", city="bangalore",
                             employees="350 employees"), CFG.sources["licensed_data"])
        assert rec.values["city"] == "Bengaluru"
        assert rec.values["country"] == "IN"
        assert rec.values["employee_band"] == "201-500"


# --- dedupe -----------------------------------------------------------------------
M, R = CFG.dedupe.merge_at, CFG.dedupe.review_from


class TestDedupe:
    def test_same_domain_merges(self):
        a = Simple("Northwind Analytics", "northwind.example", "GB")
        b = Simple("Northwind Data Ltd", "northwind.example", "GB")
        assert decide(a, b, M, R)[0] == "merge"

    def test_never_merge_on_name_alone_when_domains_differ(self):
        a = Simple("Kestrel Logistics Ltd", "kestrel.example", "GB")
        b = Simple("Kestrel Logistics Ltd", "kestrel-uk.example", "GB")
        assert decide(a, b, M, R) == ("distinct", 0.0, "domains differ")

    def test_same_name_and_country_merges_when_a_domain_is_missing(self):
        a = Simple("ASHBY & LOWE RETAIL LIMITED", None, "GB")
        b = Simple("Ashby and Lowe Retail Ltd", "ashbylowe.example", "GB")
        assert decide(a, b, M, R)[0] == "merge"

    def test_same_name_different_country_is_distinct(self):
        assert decide(Simple("Orchid Health", None, "SG"), Simple("Orchid Health", None, "IN"), M, R)[0] == "distinct"

    def test_trigram_above_merge_threshold_merges(self):
        a = Simple("Pemberton Steel Fabrications Limited", None, "GB")
        b = Simple("Pemberton Steel Fabrication", "pemberton-steel.example", "GB")
        decision, sim, _ = decide(a, b, M, R)
        assert sim >= M and decision == "merge"

    def test_trigram_in_review_band_goes_to_review(self):
        a = Simple("Oakhurst Health Partners Ltd", None, "GB")
        b = Simple("Oakhurst Health Partnership", "oakhurst-health.example", "GB")
        decision, sim, _ = decide(a, b, M, R)
        assert R <= sim < M and decision == "review"

    def test_similarity_is_symmetric_and_bounded(self):
        assert similarity("abc def", "abc def") == 1.0
        assert similarity("", "abc") == 0.0
        assert similarity("kestrel logistics", "kestrel logistic") == similarity("kestrel logistic", "kestrel logistics")

    def test_transitive_merge_cannot_join_two_domains(self):
        ents = [Simple("Falcon Gate", "falcon-a.example", "AE"),
                Simple("Falcon Gate", None, "AE"),
                Simple("Falcon Gate", "falcon-b.example", "AE")]
        clusters, _ = cluster(ents, M, R)
        for group in clusters:
            assert len({ents[i].domain for i in group if ents[i].domain}) <= 1


# --- confidence -------------------------------------------------------------------
class TestConfidence:
    def test_single_registry_source(self):
        m = merge([SourceValues("ch", "1", 0.95, {"name": "Acme", "country": "GB"})])
        assert m.confidence == 0.95 and m.agreement == 1.0

    def test_weighted_mean_when_sources_agree(self):
        m = merge([
            SourceValues("ch", "1", 0.95, {"name": "Acme", "country": "GB"}),
            SourceValues("web", "2", 0.7, {"name": "Acme Ltd", "country": "GB"}),
        ])
        assert m.confidence == round((0.95 * 2 + 0.7 * 2) / 4, 3)

    def test_disagreement_lowers_confidence_and_most_reliable_value_wins(self):
        m = merge([
            SourceValues("dir", "1", 0.6, {"name": "Acme", "country": "AE", "founded_year": 2005}),
            SourceValues("web", "2", 0.7, {"name": "Acme", "country": "AE", "founded_year": 2011}),
        ])
        assert m.values["founded_year"] == 2011
        assert m.conflicts == ["founded_year"]
        assert m.confidence < 0.6


# --- licence guard + planner ----------------------------------------------------------
class TestLicence:
    @pytest.mark.parametrize("source,match", [
        ("premium_intent_data", "not licensed"),
        ("linkedin", "terms forbid"),
        ("made_up_source", "not a known connector"),
    ])
    def test_disallowed_source_is_a_policy_error(self, source, match):
        with pytest.raises(planner.PolicyError, match=match):
            planner.check_licence(CFG, TENANT, [source])

    def test_licence_is_per_tenant(self):
        planner.check_licence(CFG, TENANT, ["mca_registry_export"])
        with pytest.raises(planner.PolicyError):
            planner.check_licence(CFG, "tenant-b", ["mca_registry_export"])

    def test_runner_rechecks_licence(self):
        inp = DiscoveryInput(criteria=ICPCriteria(countries=["GB"]), sources=["premium_intent_data"],
                             idempotency_key=JOB_C)
        with pytest.raises(planner.PolicyError):
            collect(inp, TENANT, _registry_call())

    def test_country_strategy(self):
        plan = planner.plan(CFG, TENANT, ["GB", "IN", "SG", "AE", "US"], None)
        assert plan["GB"][0] == "companies_house"
        assert plan["IN"][0] == "mca_registry_export"
        assert plan["SG"][0] == "acra_registry_export"
        assert plan["AE"][0] == "uae_freezone_directory"
        assert plan["US"] == ["licensed_data"]

    def test_unlicensed_sources_never_planned(self):
        plan = planner.plan(CFG, "tenant-b", ["IN"], None)
        assert plan["IN"] == ["licensed_data"]


# --- ICP refusal through the graph (§3.8 ICP validation) ------------------------------
class TestRefusals:
    @pytest.mark.parametrize("query,needle", [
        ("Software companies in India founded after 2020 and before 2010", "founded_after"),
        ("Find 900 software companies in the UK", "max_results"),
        ("Find companies in Atlantis", "no supported country"),
        ("Healthcare companies in the UAE using premium intent data", "not licensed"),
    ])
    def test_refused_with_reason_before_any_job(self, query, needle, isolated_db):
        r = run_agent(AgentRequest(query=query))
        assert r.needs_human
        assert needle in r.answer_text
        assert "refused before any job" in (r.unresolved_reason or "")
        assert not r.table and not r.citations
        store = TenantStore(connect(isolated_db), TENANT)
        assert store.count("companies") == 0
        assert store.conn.execute("SELECT COUNT(*) FROM discovery_jobs").fetchone()[0] == 0

    def test_structured_icp_from_the_form(self):
        r = run_agent(AgentRequest(query="(ICP form)", context={
            "criteria": {"countries": ["SG"], "industries": ["logistics"], "founded_after": 2005},
            "sources": ["acra_registry_export"], "max_results": 10,
        }))
        assert not r.needs_human
        assert {c.doc_id for c in r.citations} == {"acra_registry_export"}

    def test_structured_icp_invalid_from_the_form(self):
        r = run_agent(AgentRequest(query="(ICP form)", context={
            "criteria": {"countries": ["GB"], "founded_after": 2020, "founded_before": 2000},
        }))
        assert r.needs_human and "founded_after" in r.answer_text


# --- provenance, idempotency, tenancy, verified data ----------------------------------
ALL = {"countries": ["GB", "IN", "SG", "AE"]}


class TestPersistence:
    def test_provenance_completeness(self):
        out = run_discovery(_input(ALL), TENANT, _registry_call())
        assert len(out.companies) >= 40
        by_company: dict[str, set[str]] = {}
        for s in out.sources:
            by_company.setdefault(s.company_id, set()).update(s.fields)
        for co in out.companies:
            filled = {k for k, v in co.model_dump().items()
                      if v is not None and k not in ("id", "confidence", "status")}
            missing = filled - by_company.get(co.id, set())
            assert not missing, f"{co.name}: no source row for {missing}"
            assert all(s.source_url.startswith("https://") for s in out.sources)

    def test_same_key_twice_writes_nothing(self):
        inp = _input(ALL)
        first = run_discovery(inp, TENANT, _registry_call())
        store = open_store(TENANT)
        before = (store.count("companies"), store.count("company_sources"), store.count("events"))
        second = run_discovery(inp, TENANT, _registry_call())
        assert second.replayed and second.stats.written == 0
        assert (store.count("companies"), store.count("company_sources"), store.count("events")) == before
        assert [c.id for c in second.companies] == [c.id for c in first.companies]

    def test_same_search_new_key_creates_zero_rows(self):
        run_discovery(_input(ALL, key=JOB_A), TENANT, _registry_call())
        store = open_store(TENANT)
        before = (store.count("companies"), store.count("company_sources"))
        again = run_discovery(_input(ALL, key=JOB_B), TENANT, _registry_call())
        assert not again.replayed
        assert again.stats.written == 0
        assert again.stats.merged_into_existing == len(again.companies)
        assert (store.count("companies"), store.count("company_sources")) == before

    def test_tenant_isolation(self, isolated_db):
        run_discovery(_input({"countries": ["SG"]}), TENANT, _registry_call())
        other = TenantStore(connect(isolated_db), "tenant-b")
        assert other.count("companies") == 0
        assert other.candidates({"SG"}, {"merlionfreight.example"}) == []
        out_b = run_discovery(_input({"countries": ["SG"]}, tenant="tenant-b"), "tenant-b",
                              _registry_call(), store=other)
        assert out_b.stats.written == len(out_b.companies) > 0  # did not match tenant A's rows

    def test_no_tenant_no_run(self):
        with pytest.raises(PermissionError):
            run_discovery(_input({"countries": ["SG"]}), "", _registry_call())

    def test_verified_data_is_not_overwritten_by_lower_confidence(self):
        lic = _rec("licensed_data", "L1", name="Vega Robotics Ltd", domain="vega.example",
                   country="GB", city="Leeds", employee_band="201-500", industry="manufacturing")
        call = _fake_tool({"licensed-data-sandbox": [lic]})
        first = run_discovery(_input({"countries": ["GB"]}, sources=["licensed_data"], key=VERIFY_1),
                              TENANT, call)
        company_id = first.companies[0].id
        store = open_store(TENANT)
        store.mark_verified(company_id)

        web = _rec("web_directory", "W1", name="Vega Robotics", domain="vega.example",
                   country="GB", city="York", employees="51-200", industry="manufacturing")
        call2 = _fake_tool({"web-directory-crawler": [web]})
        second = run_discovery(_input({"countries": ["GB"]}, sources=["web_directory"], key=VERIFY_2),
                               TENANT, call2)
        co = second.companies[0]
        assert co.id == company_id and co.status == "verified"
        assert co.city == "Leeds" and co.employee_band == "201-500"
        assert {s.source_code for s in second.sources} == {"licensed_data", "web_directory"}

    def test_low_confidence_is_flagged_not_published(self):
        out = run_discovery(_input({"countries": ["AE"], "states_or_cities": ["Abu Dhabi"],
                                    "industries": ["retail"]}), TENANT, _registry_call())
        assert [c.status for c in out.companies] == ["pending_verification"]
        assert out.stats.flagged_low_confidence == 1
        types = [r[0] for r in open_store(TENANT).conn.execute("SELECT type FROM events")]
        assert "CompanyFlaggedForVerification" in types

    def test_events_emitted_for_new_companies(self):
        out = run_discovery(_input({"countries": ["SG"]}), TENANT, _registry_call())
        events = open_store(TENANT).conn.execute(
            "SELECT COUNT(*) FROM events WHERE type = 'CompanyDiscovered'").fetchone()[0]
        assert events == out.stats.written > 0

    def test_review_pairs_are_queued_not_merged(self):
        out = run_discovery(_input({"countries": ["GB"], "industries": ["healthcare"],
                                    "states_or_cities": ["London"]}), TENANT, _registry_call())
        assert len(out.companies) == 2
        assert out.review_queue and out.review_queue[0].similarity < CFG.dedupe.merge_at
        assert open_store(TENANT).count("dedupe_review_queue") == 1

    def test_unknown_values_do_not_match_a_filter(self):
        out = run_discovery(_input({"countries": ["GB"], "employee_bands": ["11-50"]}),
                            TENANT, _registry_call())
        assert all(c.employee_band == "11-50" for c in out.companies)

    def test_max_results_caps_output(self):
        out = run_discovery(_input(ALL, max_results=5), TENANT, _registry_call())
        assert len(out.companies) == 5


class TestPartialResults:
    def test_failing_source_gives_partial_result(self):
        recs = {"licensed-data-sandbox": [_rec("licensed_data", "L1", name="Acme Ltd",
                                               country="GB", domain="acme.example")]}
        call = _fake_tool(recs, failing={"companies-house-read"})
        out = run_discovery(_input({"countries": ["GB"]}), TENANT, call)
        assert out.status == "partial"
        assert "companies_house" in out.stats.errors_by_source
        assert [c.name for c in out.companies] == ["Acme Ltd"]

    def test_all_sources_failing(self):
        call = _fake_tool({}, failing={"companies-house-read", "licensed-data-sandbox",
                                       "web-directory-crawler"})
        out = run_discovery(_input({"countries": ["GB"]}), TENANT, call)
        assert out.status == "failed" and not out.companies

    def test_connector_cannot_speak_for_another_source(self):
        bad = _rec("companies_house", "X", name="Spoof Ltd", country="GB")
        call = _fake_tool({"licensed-data-sandbox": [bad]})
        out = run_discovery(_input({"countries": ["GB"]}, sources=["licensed_data"]), TENANT, call)
        assert "licensed_data" in out.stats.errors_by_source and not out.companies


# --- query parser -------------------------------------------------------------------
class TestParser:
    @pytest.mark.parametrize("text,expect", [
        ("Find manufacturing companies in the United Kingdom founded before 2000",
         {"countries": ["GB"], "industries": ["manufacturing"], "founded_before": 2000}),
        ("IT services companies in India with 201-500 employees",
         {"countries": ["IN"], "industries": ["it_services"], "employee_bands": ["201-500"]}),
        ("Logistics firms in Bangalore and Chennai since 2010",
         {"countries": ["IN"], "states_or_cities": ["Bengaluru", "Chennai"], "founded_after": 2010}),
        ("Retail companies in Abu Dhabi", {"countries": ["AE"], "states_or_cities": ["Abu Dhabi"]}),
        ('Fintech companies in Singapore named "ledger"', {"keywords": ["ledger"]}),
        ("Healthcare companies in the UK founded between 1990 and 2005",
         {"founded_after": 1989, "founded_before": 2006}),
    ])
    def test_rules(self, text, expect):
        got = query_parser.parse(text).criteria
        for k, v in expect.items():
            assert got.get(k) == v, (k, got)

    @pytest.mark.parametrize("text,count", [
        ("Find 900 software companies in the UK", 900),
        ("top 20 logistics companies in India", 20),
        ("Manufacturing companies in the UK founded before 2000", None),
        ("201-500 employees IT services companies in India", None),
    ])
    def test_result_count(self, text, count):
        assert query_parser.parse(text).max_results == count

    def test_contradictions_are_reported_not_repaired(self):
        got = query_parser.parse("Software companies in India founded after 2020 and before 2010").criteria
        assert got["founded_after"] == 2020 and got["founded_before"] == 2010

    def test_source_mentions(self):
        assert query_parser.parse("UK firms from Companies House").sources == ["companies_house"]

    def test_model_fallback_output_is_filtered(self):
        def fake_call(_model, _prompt):
            return '{"countries": ["DE"], "industries": ["software"], "drop_tables": true}'
        assert query_parser.parse_with_model("x", None, fake_call) == {
            "countries": ["DE"], "industries": ["software"]}
        assert query_parser.parse_with_model("x", None, lambda *_: "not json") is None


# --- Companies House client ---------------------------------------------------------
CH_BASE = "https://api.company-information.service.gov.uk"


class TestCompaniesHouse:
    def test_params(self):
        icp = ICPCriteria(countries=["GB"], industries=["software"], founded_after=2005,
                          founded_before=2020, states_or_cities=["London", "Leeds"], keywords=["data"])
        params = build_params(icp, 50)
        assert [p["location"] for p in params] == ["London", "Leeds"]
        p = params[0]
        assert p["incorporated_from"] == "2006-01-01" and p["incorporated_to"] == "2019-12-31"
        assert "62012" in p["sic_codes"].split(",")
        assert p["company_status"] == "active" and p["size"] == 50
        assert p["company_name_includes"] == "data"

    def test_map_item(self):
        rec = map_item({"company_name": "ACME LIMITED", "company_number": "01234567",
                        "date_of_creation": "1987-03-12", "sic_codes": ["25620"],
                        "registered_office_address": {"locality": "London"}}, NOW, False)
        assert rec.source_url.endswith("/company/01234567")
        assert rec.fields["country"] == "GB" and rec.fields["registry_id"] == "01234567"
        assert "domain" not in rec.fields and "employees" not in rec.fields

    def _client(self, handler, **kw):
        return CompaniesHouseClient("test-key", CH_BASE, CFG.fetch_allowlist,
                                    transport=httpx.MockTransport(handler), backoff=0,
                                    limiter=RateLimiter(1000, 1), **kw)

    def test_retries_429_then_succeeds_with_basic_auth(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(429)
            return httpx.Response(200, json={"items": [{"company_number": "1"}], "hits": 1})

        out = self._client(handler).advanced_search({"company_status": "active"})
        assert out["hits"] == 1 and len(calls) == 2
        assert calls[0].headers["authorization"].startswith("Basic ")
        assert calls[0].url.path == "/advanced-search/companies"

    def test_gives_up_after_retries(self):
        client = self._client(lambda r: httpx.Response(503), max_retries=2)
        with pytest.raises(RuntimeError, match="after 3 attempts"):
            client.advanced_search({})

    def test_404_means_no_matches(self):
        assert self._client(lambda r: httpx.Response(404)).advanced_search({})["items"] == []

    def test_missing_key_and_allowlist(self):
        with pytest.raises(PermissionError, match="COMPANIES_HOUSE_API_KEY"):
            CompaniesHouseClient("", CH_BASE, CFG.fetch_allowlist)
        with pytest.raises(PermissionError, match="allow-list"):
            CompaniesHouseClient("k", "https://evil.example", CFG.fetch_allowlist)

    def test_offline_fixture_excludes_dissolved(self):
        names = [r.fields["name"] for r in CompaniesHouseFixture().search(
            ICPCriteria(countries=["GB"]), ["GB"], 500)]
        assert "ELDON COACHWORKS LIMITED" not in names and len(names) == 13


# --- MCP server (the real integration's transport) --------------------------------------
class TestMcpServer:
    async def test_in_process_tool_call(self, monkeypatch):
        from mcp import Client

        import mcp_servers.companies_house_read as srv
        monkeypatch.setattr(srv, "CompaniesHouseConnector", CompaniesHouseFixture)
        async with Client(srv.server) as client:
            tools = await client.list_tools()
            assert [t.name for t in tools.tools] == ["companies-house-read"]
            result = await client.call_tool("companies-house-read", {
                "criteria": {"countries": ["GB"], "industries": ["software"]},
                "countries": ["GB"], "limit": 10,
            })
        assert not result.is_error
        data = result.structured_content
        data = data.get("result", data)
        assert data["source_code"] == "companies_house" and data["records"]

    def test_stdio_live_path_surfaces_missing_key(self, monkeypatch):
        """Spawns the real MCP server over stdio. No key -> a failed ToolCall, not a crash."""
        from app.config import get_settings
        monkeypatch.setenv("AGENT_MODE", "live")
        monkeypatch.delenv("COMPANIES_HOUSE_API_KEY", raising=False)
        monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "")
        get_settings.cache_clear()
        try:
            call = get_registry(get_spec()).call(
                "companies-house-read", criteria={"countries": ["GB"]}, countries=["GB"], limit=5
            )
        finally:
            get_settings.cache_clear()
        assert not call.ok
        assert "COMPANIES_HOUSE_API_KEY" in (call.error or "")


# --- end to end through the graph ---------------------------------------------------
class TestGraph:
    def test_uk_manufacturing(self):
        r = run_agent(AgentRequest(query="Find manufacturing companies in the United Kingdom founded before 2000"))
        assert not r.needs_human
        assert r.table and r.table.columns[0] == "Company"
        assert "companies_house" in {c.doc_id for c in r.citations}
        assert 0.6 <= (r.confidence or 0) <= 1
        assert all(row[5] < 2000 for row in r.table.rows)

    def test_zero_results_escalate_without_inventing(self):
        r = run_agent(AgentRequest(query="Mining companies in Singapore"))
        assert r.needs_human and not r.table
        assert "Nothing is invented" in r.answer_text
        assert r.unresolved_reason == "No company matched from authorised sources"

    def test_low_confidence_job_escalates_and_still_shows_flagged_rows(self):
        r = run_agent(AgentRequest(query="Retail companies in Abu Dhabi"))
        assert r.needs_human and "below" in (r.unresolved_reason or "")
        assert r.table and r.table.rows[0][-1] == "pending_verification"
