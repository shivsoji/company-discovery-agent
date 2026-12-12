# AlphaHelion Agent Template

The shared starting point for every agent in the Agent Lab programme
(foundation component **F5**). Clone it, fill `agent.yaml`, build your graph
logic, ship a demo by Friday.

```
agent.yaml          ← THE ONLY FILE YOU EDIT for configuration
backend/            FastAPI + LangGraph service
frontend/           Next.js demo surface (AlphaHelion brand)
.github/workflows/  CI: secret scan · governance tests · eval gate
```

Both halves read `agent.yaml`. The backend loads it directly; the frontend
generates `agent.config.ts` from it (`npm run sync`, which runs automatically
before dev and build). One source of truth, so the UI can never claim an
autonomy tier the service isn't enforcing.

## Day 1 — running in under 10 minutes

```bash
# backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env                 # AGENT_MODE=offline needs no key
uvicorn app.main:app --reload --port 8080

# frontend (second terminal)
cd frontend
npm install
cp .env.example .env.local
npm run dev                          # http://localhost:3000
```

**Offline mode** runs the whole graph with a deterministic stub instead of a
model, so you can work on Day 1 before your gateway key arrives, and CI can run
without spending anything. Switch to live when you have your key:

```bash
# backend/.env
AGENT_MODE=live
GATEWAY_API_KEY=sk-litellm-...       # YOUR virtual key. Never a provider key.
```

```bash
# frontend/.env.local
NEXT_PUBLIC_MOCK=false
AGENT_SERVICE_URL=http://localhost:8080
```

## What you actually build

| You write | You don't touch |
|---|---|
| `agent.yaml` — the whole configuration | `app/main.py`, `app/config.py`, `app/guardrails.py` |
| `app/graph/nodes.py` — retrieval and prompt for *your* agent | `app/graph/build.py` graph wiring, `decide` / `guard_input` nodes |
| `app/tools/mocks.py` — your mocked dependencies | `frontend/` anything |
| `evals/cases.yaml` — your ≥10 test cases | CI gates |

The `guard_input` and `decide` nodes are governance. If your agent needs them
to behave differently, that's a template change for everyone — raise it at the
Friday review, don't fork it.

## The rules the template enforces for you

These are in code, not in a prompt, because a prompt can be talked out of a rule:

- **One real integration.** More than one entry under `tools.real` raises at
  startup. Mock the rest — this is what makes a one-week agent possible.
- **Always-escalate topics.** Listed in `agent.yaml`, they route to a human
  regardless of confidence, and the drafted answer is **discarded**, not shown.
- **Confidence threshold + citation requirement.** Below threshold, or an
  uncited answer where citations are required, escalates.
- **PII masking** before anything reaches a model or a log.
- **Prompt-injection detection** on input; retrieved text is data, never
  instructions.
- **No secrets in code.** gitleaks blocks the merge; keys come from the
  environment and, in production, GCP Secret Manager.

## Eval Card (SOP gate D)

```bash
cd backend
python -m evals.run_evals            # prints the card
python -m evals.run_evals --json     # used by CI
```

```
  EVAL CARD — HR Onboarding Concierge (Advisor)
  ----------------------------------------------------------
  Task accuracy        100.0%  (12/12)   target 85%  [PASS]
  Latency P95          4.3 ms   (median 4.1 ms)
  Tool success rate    100.0%
  Cost per run         from gateway usage report
```

CI fails the build below your target accuracy, so a broken agent can't quietly
reach the review. Note that **offline evals verify the graph and the governance,
not answer quality** — run them in live mode before Friday.

Write at least 10 cases in `evals/cases.yaml`, and include escalation cases: an
agent that never refuses hasn't been tested.

## Archetype → graph shape

`archetype` in `agent.yaml` selects the shape. All shapes start with `guard`
and end with `decide → finalize`; governance is not archetype-specific.

| Archetype | Shape |
|---|---|
| Advisor, Copilot, Sentinel | guard → profile → retrieve → reason → decide → finalize |
| Extractor, Validator | guard → profile → reason → decide → finalize |

## Deploy (Cloud Run)

```bash
cd backend  && gcloud run deploy my-agent-api --source . --region asia-south1
cd frontend && gcloud run deploy my-agent-ui  --source . --region asia-south1
```

Set `AGENT_SERVICE_URL` on the UI service to the API's URL. Put IAP in front of
any link that goes to someone outside the team — these are sandbox demos, and
the footer says commercial-in-confidence for a reason.

## Before you submit on Thursday

- [ ] `agent.yaml` matches your signed Agent Charter
- [ ] ≥10 eval cases including escalation and a security case
- [ ] `pytest -q` and `python -m evals.run_evals` both pass
- [ ] Demo recording (90–120s) in the repo, ending with an escalation
- [ ] README updated with anything specific to your agent
- [ ] You can explain every line you're shipping
