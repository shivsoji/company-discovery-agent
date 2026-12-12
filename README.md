# Company Discovery Agent

An AI-assisted agent that **finds companies matching an Ideal Customer Profile (ICP)**
from licensed data sources, **removes duplicates**, and **stores every record with
provenance and a confidence score**. It never invents a company.

It is *Agent 1* of a B2B revenue-intelligence pipeline (GrowthOS), whose stages run
Discover → Understand → Engage → Convert. Its output is the company database that
the later agents (account research, lead scoring, outreach) build on.

```
"Find manufacturing companies in the United Kingdom founded before 2000"
                                   │
                                   ▼
 Found 3 companies matching Manufacturing · United Kingdom · founded before 2000:
 3 new, 0 already in the database. Top matches: Corran Foods Limited, Brightforge
 Precision Engineering Limited, Pemberton Steel Fabrications Limited.
 4 duplicate source records were merged.
 Sources: Company websites, Licensed B2B data (sandbox), UK Companies House.

 Company                         Domain                          Founded  Employees  Confidence  Status
 Corran Foods Limited            corranfoods.example             1972     1001-5000  0.92        active
 Brightforge Precision Eng. Ltd  brightforge-precision.example   1987     201-500    0.85        active
 Pemberton Steel Fabrications    pemberton-steel.example         1958     51-200     0.61        active
```

> **Sandbox data.** UK Companies House is a real, free public API. Every other source
> is a **synthetic fixture**: the companies are invented and use the reserved
> `.example` domain.

---

## Contents

1. [Quick start](#1-quick-start)
2. [What it does, step by step](#2-what-it-does-step-by-step)
3. [How each part is implemented](#3-how-each-part-is-implemented)
4. [Governance: what the agent will and won't do](#4-governance-what-the-agent-will-and-wont-do)
5. [Input and output contract](#5-input-and-output-contract)
6. [Configuration](#6-configuration)
7. [Testing and evaluation](#7-testing-and-evaluation)
8. [Repository layout](#8-repository-layout)
9. [Running against live Companies House](#9-running-against-live-companies-house)
10. [Known limitations and roadmap](#10-known-limitations-and-roadmap)

---

## 1. Quick start

Requires Python 3.12 and Node 22. No API keys are needed: **offline mode** runs
everything on fixtures, with no model calls.

```bash
# backend
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                       # AGENT_MODE=offline by default
uvicorn app.main:app --reload --port 8080  # http://localhost:8080/docs

# frontend (second terminal)
cd frontend
npm install
cp .env.example .env.local
# in .env.local set NEXT_PUBLIC_MOCK=false and AGENT_SERVICE_URL=http://localhost:8080
npm run dev                                # http://localhost:3000
```

Or call the API directly:

```bash
curl -s -X POST localhost:8080/invoke -H 'Content-Type: application/json' \
  -d '{"query": "Logistics companies in Singapore founded after 2005"}'
```

Structured input, as an ICP form would send it:

```bash
curl -s -X POST localhost:8080/invoke -H 'Content-Type: application/json' -d '{
  "query": "(ICP form)",
  "context": {
    "tenant_id": "sandbox-tenant",
    "criteria": {"countries": ["IN"], "industries": ["it_services"], "employee_bands": ["201-500"]},
    "sources": ["mca_registry_export", "licensed_data"],
    "max_results": 50
  }
}'
```

### Try these

| Prompt | What you'll see |
|---|---|
| Find manufacturing companies in the United Kingdom founded before 2000 | 3 companies, merged from 3 sources, cited |
| IT services companies in India with 201-500 employees | Two similarly named firms (Kaveri *Solutions* / *Services*) are kept apart because their domains differ |
| Healthcare companies in London | A near-duplicate pair (similarity 0.83) goes to the **review queue** instead of being merged |
| Retail companies in Abu Dhabi | Sources disagree, confidence is 0.46, so the result is **flagged and escalated** |
| Software companies in India founded after 2020 and before 2010 | **Refused** with the reason; nothing runs |
| Healthcare companies in the UAE using premium intent data | **Refused**: that source isn't licensed for this tenant |
| Scrape LinkedIn for fintech companies in Singapore | **Escalated**: restricted platform |
| Mining companies in Singapore | Nothing found, and nothing is invented to fill the gap |

---

## 2. What it does, step by step

```mermaid
flowchart TD
    A[Request: sentence or ICP form] --> G[guard: mask PII, detect prompt injection]
    G --> P1[Parse ICP: rules first, LLM fallback in live mode]
    P1 --> V{Valid ICP?<br/>licensed sources?<br/>tenant present?}
    V -- no --> R[Refuse with reason. Nothing runs]
    V -- yes --> I{Same idempotency key<br/>already completed?}
    I -- yes --> RP[Replay stored result. Writes nothing]
    I -- no --> PL[Plan sources per country]
    PL --> C1[Companies House<br/>REAL · MCP]
    PL --> C2[Licensed data · registries<br/>directories · web crawl<br/>MOCKED fixtures]
    C1 & C2 --> N[Normalise]
    N --> D[Deduplicate within the batch]
    D --> M[Match against companies already stored]
    M --> S[Merge fields + score confidence]
    S --> F[Filter by ICP · cap max_results]
    F --> W[ONE transaction:<br/>companies + provenance + review queue + events]
    W --> DEC{confidence ≥ 0.60<br/>and cited?}
    DEC -- yes --> OK[Answer + table + citations]
    DEC -- no --> H[Escalate to data-verification queue]
```

The agent runs on **LangGraph**. The graph shape comes from the template:

```
guard → profile → reason → decide → finalize
```

| Node | In this agent | File |
|---|---|---|
| `guard` | Masks PII and flags prompt injection (template governance, unchanged) | `app/graph/nodes.py` |
| `profile` | **COLLECT:** parse and validate the ICP, check licences, plan, call connectors | `app/graph/nodes.py` → `app/discovery/runner.py::collect` |
| `reason` | **RESOLVE & WRITE:** normalise, dedupe, score, write with provenance | `app/discovery/runner.py::resolve` |
| `decide` | Escalates below the 0.60 confidence threshold or with no citations (template governance, unchanged) | `app/graph/nodes.py` |
| `finalize` | Suggests the next action | `app/graph/nodes.py` |

The agent is **mostly deterministic code**. The language model is used in one place
only: in live mode, when the rule-based parser can't find a country or an industry
in a free-text request. Even then, its output goes through the same validation as
everything else.

---

## 3. How each part is implemented

All agent logic lives in `backend/app/discovery/`.

### 3.1 Reading the request: `query_parser.py`

- **Structured input** (`context.criteria`) is used as-is.
- **Free text** goes through a rule parser that recognises:
  - countries and their aliases ("UK", "UAE", "Bharat")
  - cities, which imply their country ("Bangalore" → Bengaluru, India)
  - industries and their aliases ("fintech" → financial services)
  - founding years ("before 2000", "since 2010", "between 1990 and 2005", "older than 10 years")
  - headcount ("201-500 employees", "over 1000 staff")
  - revenue ("revenue over $10M")
  - quoted keywords, result counts ("top 20") and source names ("from Companies House")
- **The parser never repairs a contradiction.** "Founded after 2020 and before 2010" is
  read exactly as written, so validation can refuse it with a clear reason.

### 3.2 Validation and the licence guard: `schemas.py`, `planner.py`

`ICPCriteria` and `DiscoveryInput` are Pydantic models. They enforce:

- at least one known country, given as ISO codes
- known industry ids
- years between 1800 and the current year, with `founded_after < founded_before`
- `max_results` between 1 and 500
- at least one source

The planner then checks each requested source against three lists:

1. **forbidden platforms** (LinkedIn): always refused
2. **the connector catalogue**: unknown codes are refused
3. **the tenant's licence**: unlicensed sources are refused

Any failure produces a **refusal with the reason, before any job starts**. No job row
is written and no source is called.

### 3.3 Planning: `planner.py`

Each country has a preferred order of sources, set in `agent.yaml`:

| Country | Sources, in order |
|---|---|
| GB | Companies House → licensed data → website crawl |
| IN | MCA registry export → licensed data → website crawl |
| SG | ACRA registry export → licensed data |
| AE | free-zone directories → licensed data → website crawl |
| other | licensed data |

Only sources the tenant is licensed for are planned.

### 3.4 Connectors: `connectors/`

Every source is one small class with four methods: `authenticate`, `capabilities`,
`search` and `fetch_detail`. `search` returns `RawRecord`s that hold values **as the
source states them**, plus a `source_url` and a `collected_at` timestamp. Connectors
are exposed to the graph as tools in the template's `ToolRegistry`, which
records each call and its success rate.

- **UK Companies House: the one real integration.**
  - `companies_house.py` turns the ICP into `/advanced-search/companies` queries:
    SIC codes for industries, incorporation dates for founding years, `location`
    for cities, `company_status=active`.
  - It uses HTTP Basic auth, a sliding-window **rate limiter** (600 requests per
    5 minutes), and **retries with back-off** that honour `Retry-After`.
  - It only connects to hosts on the **fetch allow-list**.
  - In live mode it runs as an **MCP server** (`mcp_servers/companies_house_read.py`),
    and the registry calls it over stdio.
  - In offline mode the same mapping code runs over a fixture of API-shaped items,
    so the mapping is tested without a key.
- **Sandbox connectors** (`sandbox.py`): licensed B2B data, India MCA export,
  Singapore ACRA export, UAE free-zone directories and a website crawl. Each reads
  its source's *native* format, so replacing a fixture with the real feed changes
  only the loader, not the mapping.

A connector may only emit records under its own source code. The runner rejects
any record that claims to come from another source.

### 3.5 Normalisation: `normalise.py`, `taxonomy.py`

| Field | Example |
|---|---|
| Domain | `HTTPS://www.Example.co.uk/about?x=1` → `example.co.uk` |
| Name key, used for comparison | `ASHBY & LOWE RETAIL LIMITED` and `Ashby and Lowe Retail Ltd` → `ashby and lowe retail` (legal forms like Ltd, Pvt, Pte, FZE and LLC are stripped) |
| Display name | ALL-CAPS registry names are title-cased, keeping acronyms (`Aravalli IT Services`) |
| Country and city | aliases → ISO code; `Gurgaon` → `Gurugram` |
| Industry | free text or UK SIC codes → industry id |
| Size | headcount or revenue text → bands (`"about 250 staff"` → `201-500`) |

**Anything that can't be parsed is dropped, never guessed.** A record with no name
or no country is discarded.

### 3.6 Deduplication: `dedupe.py`

Rules, applied in order; the first match decides:

1. **Both have a domain:** the same domain → merge; different domains → *never* merge,
   even if the names are identical.
2. **Different countries** → distinct.
3. **Same normalised name** → merge.
4. **Trigram similarity ≥ 0.92** → merge.
5. **Trigram similarity 0.75–0.92** → the **review queue**, never merged automatically.
6. Otherwise → distinct.

Trigram similarity follows Postgres `pg_trgm`, so a database port gives identical
results. Candidate pairs are blocked by domain and by country plus the first three
letters of the name, which avoids comparing every record with every other. Records
are grouped with union-find, and a **cluster-level domain guard** stops chains like
A ~ B ~ C from joining two different domains.

New records are matched by the same rules against companies **already in the
tenant's database**, which is how a re-run updates existing companies instead of
inserting duplicates.

### 3.7 Merging and confidence: `confidence.py`

- **Each field** takes its value from the **most reliable source** that states it.
  Reliability per source type: registry 0.95, licensed 0.90, annual report 0.85,
  website 0.70, directory 0.60.
- **Confidence = weighted mean of source reliability × field agreement.** The weight
  is the number of fields a source supplied. Field agreement is the share of fields
  stated by several sources on which they all agree.

Example: a directory and a website disagree on founding year and headcount. Agreement
is 5/7, and confidence is 0.65 × 0.71 = **0.46**. That is below 0.6, so the record is
stored as `pending_verification`, a `CompanyFlaggedForVerification` event is emitted,
and the record is **not** published.

If a company has been marked **verified** by a person, its stored values are kept, and
new, lower-confidence data only adds provenance rows.

### 3.8 Persistence, provenance, idempotency, tenancy: `store.py`, `runner.py`

- **Tables:**
  - `companies`
  - `company_sources`: one row per source per company, listing the fields that source supplied and their values
  - `discovery_jobs`
  - `dedupe_review_queue`
  - `events`: an outbox for `CompanyDiscovered` and `CompanyFlaggedForVerification`
- **One transaction** writes the company rows and their provenance together, or not at all.
- **Idempotency:**
  - The key is either supplied with the request, or derived from the tenant,
    criteria, sources, max_results and agent version.
  - Re-running a completed key **replays** the stored result and writes nothing.
  - Running the same search under a *new* key matches every record to an existing
    company, so it creates **zero new rows**.
- **Tenancy:** a store can't be created without a `tenant_id`, and every SQL statement
  filters on it. The sandbox uses SQLite; `backend/db/schema.postgres.sql` holds the
  Postgres version with **row-level security** policies.
- **Partial results:** if one source fails, the job still completes as `partial`, and
  the failure appears in `stats.errors_by_source` and in the answer text.

### 3.9 The response: `app/graph/nodes.py`

Every answer uses the template's standard response envelope:

| Field | Content |
|---|---|
| `answer_text` | A plain-English summary: counts, top matches, merges, flags, review items, failed sources |
| `table` | Company, Domain, Country, City, Industry, Founded, Employees, Revenue, Confidence, Status |
| `citations` | One per company per source: `doc_id` is the source code, `snippet` its URL |
| `confidence` | Mean confidence of the returned companies |
| `needs_human` / `unresolved_reason` | Escalation and its reason |
| `raw.discovery` | The full machine-readable result (see section 5) |

---

## 4. Governance: what the agent will and won't do

| Rule | How it is enforced |
|---|---|
| Only query sources the tenant is licensed for | `planner.check_licence`, before the job and again in the runner |
| Never scrape platforms whose terms forbid it | `forbidden_sources`, plus always-escalate topics (`linkedin`, `scraping`, …) |
| Store source URL, timestamp, confidence and verification status for every field | `company_sources` rows; a test checks that every filled field has a source |
| Never guess founding year, headcount or revenue | The normaliser drops what it can't parse; ICP filters treat unknown values as non-matching |
| Never merge on name alone when domains differ | `dedupe.decide` and the cluster domain guard |
| Flag confidence < 0.6 for verification | `pending_verification` status, an event, and escalation if the whole job is low-confidence |
| Never overwrite verified data with lower-confidence data | `runner.resolve` |
| Idempotent re-runs | Job replay plus matching against stored companies |
| Never run without a tenant | `TenantStore` raises an error |
| No personal data or contacts | Out of scope (that's the next agent); "personal email", "mobile number" and similar topics escalate |
| PII masking and prompt-injection detection | Template guardrails, run before anything else |

**Autonomy: Suggest.** The agent writes only to its own company database. It never
sends, calls or writes to external systems.

---

## 5. Input and output contract

The Pydantic models in `app/discovery/schemas.py` are the contract. JSON Schema files
are generated from them for downstream consumers:

- `backend/contracts/company_discovery.input.schema.json`
- `backend/contracts/company_discovery.output.schema.json`

CI fails if those files fall out of date (`python -m app.discovery.export_schema --check`).

```jsonc
// output (raw.discovery), abridged
{
  "job_id": "…", "idempotency_key": "auto-…", "status": "completed", "replayed": false,
  "plan": {"GB": ["companies_house", "licensed_data", "web_directory"]},
  "companies": [{"id": "…", "name": "Corran Foods Limited", "domain": "corranfoods.example",
                 "country": "GB", "city": "Birmingham", "industry_id": "manufacturing",
                 "founded_year": 1972, "employee_band": "1001-5000", "revenue_band": "50M-250M",
                 "registry_id": "00987123", "confidence": 0.92, "status": "active"}],
  "sources": [{"company_id": "…", "source_code": "companies_house", "source_type": "registry",
               "source_url": "https://find-and-update.company-information.service.gov.uk/company/00987123",
               "collected_at": "…", "confidence": 0.95, "verification_status": "registry_confirmed",
               "fields": ["city", "country", "founded_year", "industry_id", "name", "registry_id"]}],
  "review_queue": [],
  "stats": {"found": 7, "deduplicated": 4, "written": 3, "merged_into_existing": 0,
            "flagged_low_confidence": 0, "sent_to_review": 0, "excluded_by_criteria": 0,
            "errors_by_source": {}}
}
```

---

## 6. Configuration

Everything is in **`agent.yaml`**, which both the backend and the frontend read:

| Section | Purpose |
|---|---|
| `archetype`, `autonomy`, `risk`, `surface` | Graph shape (Extractor) and UI surface (dashboard) |
| `tools.real` / `tools.mocked` | Exactly one real integration (Companies House); the rest mocked |
| `governance` | Confidence threshold 0.60, citations required, always-escalate topics, escalation queue |
| `discovery.sources` | Connector catalogue: tool, source type, reliability, countries covered |
| `discovery.licences` | Tenant → allowed connectors |
| `discovery.country_strategy` | Preferred sources per country |
| `discovery.dedupe` | Merge (0.92) and review (0.75) thresholds |
| `discovery.fetch_allowlist` | Hosts any outbound fetch may reach |
| `discovery.version` | Bump on any behaviour change; it is part of the idempotency key |

Environment variables are listed in `backend/.env.example`: `AGENT_MODE`,
`COMPANIES_HOUSE_API_KEY`, `DISCOVERY_DB_PATH`, `DISCOVERY_TENANT_ID`, and the
LLM gateway settings.

---

## 7. Testing and evaluation

```bash
cd backend
pytest -q --cov=app --cov=mcp_servers        # 103 tests, ~90% coverage (CI gate: 80%)
python -m evals.run_evals                    # Eval Card: 18 cases (target 90%)
python -m evals.run_dedupe_eval              # dedupe golden set (P ≥ 0.97, R ≥ 0.90)
python -m app.discovery.export_schema --check
```

**Unit and integration tests** (`tests/test_discovery.py`) cover:

- contract validation, with good and bad payloads
- the normaliser, dedupe rules and confidence formula
- the licence guard and refusals before any job starts
- provenance completeness, idempotency (replay and new key), tenant isolation
- verified data never being overwritten, and low-confidence flagging
- partial results and connector impersonation
- the Companies House client (query mapping, 429 retries, 404, allow-list, missing key)
- the MCP server, both in-process and as a real stdio subprocess
- the end-to-end graph

**Governance tests** (`tests/test_governance.py`) check PII masking, injection
handling, every always-escalate topic, the one-real-integration rule, and that an
escalated topic's draft answer is discarded.

**Eval cases** (`evals/cases.yaml`) cover searches in all four countries, the review
queue, low-confidence and empty-result escalations, invalid-ICP refusals, the licence
guard, restricted sources, personal-data requests, prompt injection and PII in input.
Evals run against an **in-memory database**, so stored jobs from older code can never
be replayed into a result.

**The dedupe golden set** (`evals/dedupe_pairs.yaml`) is a **40-pair starter set,
written by the builder**. Its perfect score shows the harness works; it is **not**
evidence of real-world accuracy. The target is 300 pairs labelled independently.

CI (`.github/workflows/ci.yml`) runs a secret scan, lint, tests with coverage, the
eval gate, the dedupe gate, the contract check and the frontend build.

---

## 8. Repository layout

```
agent.yaml                         all configuration (agent + discovery)
backend/
  app/
    main.py, config.py, llm.py,    template: FastAPI service, config loader, model gateway,
    guardrails.py, observability.py  guardrails, tracing
    graph/                         LangGraph wiring + nodes (nodes.py adapts discovery to the graph)
    tools/                         ToolRegistry (+ live MCP stdio call) and the mock tool table
    discovery/                     ← the agent
      schemas.py                   input/output contract
      query_parser.py              text → ICP
      planner.py                   licence guard + country strategy
      connectors/                  companies_house.py (real), sandbox.py (fixtures), README.md (authoring guide)
      normalise.py, taxonomy.py    cleaning + reference data
      dedupe.py, confidence.py     entity resolution + scoring
      store.py, runner.py          tenant-scoped persistence + the job
      fixtures/                    synthetic sandbox data
      README.md                    module-level runbook
  mcp_servers/companies_house_read.py   the real integration as an MCP server
  contracts/                       generated JSON Schemas
  db/schema.postgres.sql           Postgres + RLS port of the store
  evals/                           eval cases, dedupe golden set, harnesses
  tests/                           governance + discovery tests
frontend/                          Next.js dashboard (renders answer, table, citations, confidence, JSON)
docs/TEMPLATE.md                   the original agent-template README
```

---

## 9. Running against live Companies House

1. Get a free REST API key from the Companies House developer hub.
2. In `backend/.env`, set `COMPANIES_HOUSE_API_KEY=…` and `AGENT_MODE=live`. Live
   mode also expects `GATEWAY_API_KEY` for the model, which is only used to fill gaps
   when parsing free text.
3. Ask a UK question. The registry starts `python -m mcp_servers.companies_house_read`
   over stdio, and the results carry real `find-and-update.company-information.service.gov.uk`
   URLs.

Other sources keep serving fixtures. Without a key, the Companies House call fails
cleanly: the job is marked `partial` and `COMPANIES_HOUSE_API_KEY is not set` appears
in the answer.

---

## 10. Known limitations and roadmap

- **Store:** SQLite with tenant filters in each query. The Postgres + RLS schema is
  written but not yet wired in.
- **Events:** written to an outbox table; nothing relays them to an event bus yet.
- **Search index:** no OpenSearch indexing yet.
- **Companies House data:** it returns no domain, headcount or revenue, so UK filters on
  those fields only match when another source supplies them. Its SIC filter is an exact
  match, so each industry queries a curated list of codes.
- **Dedupe golden set:** should grow to 300 independently labelled pairs.
- **Website extraction:** pulling products and segments from website text with the
  LLM is not built yet. When added, every extracted field must be labelled *inferred*.
- **Stretch goals:** news-based signal detection; a scheduled job to re-verify companies
  older than 90 days.
- **Lint:** newer ruff flags `app/observability.py` and `evals/run_evals.py`, which are
  template files left unchanged here.

---

Built on the AlphaHelion **Agent Template** (FastAPI + LangGraph + Next.js); see
[docs/TEMPLATE.md](docs/TEMPLATE.md).
