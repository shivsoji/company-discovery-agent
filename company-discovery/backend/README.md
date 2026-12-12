# Backend — FastAPI + LangGraph

See the repo root README for setup. Quick reference:

    uvicorn app.main:app --reload --port 8080   # run
    pytest -q                                    # governance tests
    python -m evals.run_evals                    # Eval Card

Endpoints: `GET /healthz` · `GET /config` · `POST /invoke` · `GET /docs`

Deploy note: `agent.yaml` lives at the repo root. When building the container
from `backend/`, either copy it in first or set `AGENT_CONFIG_PATH`:

    cp ../agent.yaml . && gcloud run deploy my-agent-api --source .
