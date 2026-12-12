# Cloud Run — matches the deployment standard in Annex A
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8080

COPY pyproject.toml ./
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir .

COPY app ./app
COPY mcp_servers ./mcp_servers
COPY config ./config
# agent.yaml is copied by cloudbuild/gcloud from the repo root (see README)
ENV AGENT_CONFIG_PATH=/agent.yaml

EXPOSE 8080
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
