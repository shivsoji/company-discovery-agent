# Company Discovery Agent (GrowthOS A1)

Finds companies matching an Ideal Customer Profile from **licensed sources
only**, removes duplicates, and stores every record with provenance and a
confidence score. Never invents a company. Programme reference:
AHG/GTM/GROWTHOS/2026-11/07 §3.

## Architecture

```
 request (sentence or GO-02 ICP form)
   │
 guard ── PII mask, injection check                         (template governance)
   │
 profile = COLLECT                                          app/graph/nodes.py
   ├─ build_input    parse ICP → validate → licence guard → plan → idempotency key
   │                 (invalid ICP / unlicensed source: refused here, nothing runs)
   └─ runner.collect idempotency lookup (replay) → call each planned connector
                     through the ToolRegistry ─┬─ companies-house-read  (REAL, MCP stdio)
                                               └─ 5 sandbox connectors  (mocked fixtures)
   │
 reason = RESOLVE & WRITE                                   app/discovery/runner.py
   └─ normalise → dedupe (batch) → match existing rows → merge + confidence
      → filter by ICP → ONE transaction: companies + company_sources + events
   │
 decide ── confidence < 0.60 or no citation → human         (template governance)
   │
 finalize → AgentResponse {answer, table, citations, confidence, raw.discovery}
```

| Module | Responsibility |
|---|---|
| `schemas.py` | The §3.4 JSON contract (Pydantic). `contracts/*.schema.json` is generated from it. |
| `query_parser.py` | Sentence → ICP. Rules first; in live mode the fast model fills gaps only. Never repairs contradictions. |
| `planner.py` | Licence guard (per tenant) + per-country source strategy. |
| `connectors/` | One small class per source. See `connectors/README.md`. |
| `normalise.py` | Domain, name, country, city, industry, size bands. Unparseable → dropped, never guessed. |
| `dedupe.py` | Domain → normalised name + country → trigram ≥ 0.92 merge; 0.75–0.92 review queue. Never merges two different domains. |
| `confidence.py` | Most reliable source wins each field; confidence = weighted reliability × field agreement. |
| `store.py` | Tenant-scoped SQLite sandbox store. `db/schema.postgres.sql` is the RLS port. |
| `runner.py` | The job: collect + resolve, idempotency, partial results, events. |

Configuration lives in the `discovery:` block of `agent.yaml`: source catalogue
and reliability, licences per tenant, country strategy, dedupe thresholds,
fetch allow-list.

## How the §3.1 rules are enforced

| Rule | Where |
|---|---|
| Only licensed connectors | `planner.check_licence` (before the job) and again in `runner.collect` |
| No scraping forbidden platforms | `forbidden_sources` → policy error; "linkedin"/"scraping" are always-escalate topics |
| Source URL, timestamp, confidence, verification status for every field | `company_sources` row per source with the fields it supplied; test `test_provenance_completeness` |
| Never guess founding year / size / revenue | normaliser drops what it cannot parse; filters exclude unknown values |
| Dedupe by domain, then name + country; never merge on name when domains differ | `dedupe.decide` + the cluster-level domain guard |
| Flag confidence < 0.6 | status `pending_verification`, `CompanyFlaggedForVerification` event |
| Never overwrite verified data | `runner.resolve` keeps verified values; test `test_verified_data_is_not_overwritten…` |
| Idempotent | same key → replay; same search, new key → 0 new rows (tests) |
| Never run without a tenant | `TenantStore` raises without one |

## Runbook

```bash
cd backend
pytest -q --cov=app --cov=mcp_servers      # all tests, coverage
python -m evals.run_evals                  # Eval Card (18 cases)
python -m evals.run_dedupe_eval            # dedupe golden set P/R
python -m app.discovery.export_schema      # regenerate contracts/ after a schema change
```

**Live Companies House.** Put `COMPANIES_HOUSE_API_KEY` in `backend/.env` and set
`AGENT_MODE=live` (this also needs `GATEWAY_API_KEY`; the model is only used
as a parser fallback). The registry starts `python -m mcp_servers.companies_house_read`
over stdio for each call. Other sources stay on fixtures.

**Reset the sandbox store:** `rm -rf backend/.data`. Evals always use an
in-memory DB (`evals/__init__.py`), so a stale store cannot hide a regression.

**Bump `discovery.version` in agent.yaml on any behaviour change.** It is part
of the automatic idempotency key; without a bump, a dev store replays jobs
that older code produced.

**A source is failing:** the job still completes as `partial`; the failing
connector and its error are in `stats.errors_by_source` and the answer text.

## Known limitations (sandbox MVP)

- SQLite with WHERE-clause tenancy, not Postgres RLS. The Postgres DDL + policies
  are in `db/schema.postgres.sql` for the platform squad's migration.
- Events go to an outbox table; nothing relays them to a bus yet.
- No OpenSearch indexing yet (§3.6 week 5).
- Companies House returns no domain, headcount or revenue. UK filters on those
  fields only match where a second source supplies them.
- Companies House `sic_codes` is an exact-match filter, so each industry queries a
  curated code list (`taxonomy.py`). Widen the lists if recall is low.
- The dedupe golden set is a 40-pair starter written by the builder. The §3.8
  target is 300 pairs labelled independently. Its current score proves the harness
  works, not real-world accuracy.
- No LLM extraction from website text yet (§3.7). When it is added, every
  extracted field must be marked inferred.
