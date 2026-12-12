# GrowthOS agents: Company Discovery (A1) and Account Intelligence (A2)

Two AI agents from a B2B revenue-intelligence pipeline (**Discover → Understand → Engage →
Convert**). Each is its own instance of the AlphaHelion agent template:
- a FastAPI + LangGraph backend;
- a Next.js dashboard generated from `agent.yaml`;
- governance tests, an eval harness and a CI workflow.

| Folder | Agent | What it does | Real integration |
|---|---|---|---|
| [`company-discovery/`](company-discovery/README.md) | **A1 Company Discovery** | Finds companies that match an ICP in licensed sources, removes duplicates, and stores each one with provenance and a confidence score | UK Companies House (MCP) |
| [`account-intelligence/`](account-intelligence/README.md) | **A2 Account Intelligence** | For one A1 company: **Track A** writes a cited profile, an 8-section report and signals; **Track B** finds verified, lawfully contactable decision-makers | DNS MX lookup (MCP) |

```
 A1 company-discovery ──► companies + company_sources (sandbox DB / snapshot) ──► A2 account-intelligence
                                                                                 ├─ Track A: research report
                                                                                 └─ Track B: decision-makers
```

**How A2 reads A1's output.** A2 reads A1's SQLite store
(`company-discovery/backend/.data/discovery.sqlite`) when it exists. Otherwise it reads a
checked-in snapshot of A1's output, which is also what CI uses.

**CI.** Each agent has its own workflow, filtered by path:
- `.github/workflows/company-discovery.yml`
- `.github/workflows/account-intelligence.yml`
- `.github/workflows/secret-scan.yml` runs gitleaks on every push.

**Data.** All data is **synthetic** and uses reserved `.example` domains, apart from the
public Companies House API and public DNS. The original template guide is in
[`docs/TEMPLATE.md`](docs/TEMPLATE.md).

```bash
# run either agent (Python 3.12)
cd account-intelligence/backend      # or company-discovery/backend
python3.12 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
pytest -q && python -m evals.run_evals
uvicorn app.main:app --port 8080
```
