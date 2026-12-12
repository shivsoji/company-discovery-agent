-- Company Discovery tables for GrowthOS Postgres 16, with row-level security.
-- Port of app/discovery/store.py (SQLite sandbox). Hand this to the platform
-- squad as the basis of the Alembic migration.
--
-- The app connects as a non-owner role and runs, per request/transaction:
--     SET LOCAL app.tenant_id = '<tenant uuid>';
-- RLS then makes cross-tenant reads and writes impossible (§3.8 tenant isolation).

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE companies (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL,
    name          text NOT NULL,
    name_key      text NOT NULL,
    domain        text,
    country       char(2) NOT NULL,
    city          text,
    industry_id   text,
    founded_year  int CHECK (founded_year BETWEEN 1800 AND 2100),
    employee_band text,
    revenue_band  text,
    website       text,
    registry_id   text,
    confidence    numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    status        text NOT NULL CHECK (status IN ('active','pending_verification','verified')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_companies_domain ON companies (tenant_id, domain) WHERE domain IS NOT NULL;
CREATE INDEX ix_companies_name ON companies (tenant_id, country, name_key);
CREATE INDEX ix_companies_name_trgm ON companies USING gin (name_key gin_trgm_ops);

CREATE TABLE company_sources (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           uuid NOT NULL,
    company_id          uuid NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    source_code         text NOT NULL,
    source_type         text NOT NULL,
    source_ref          text NOT NULL,
    source_url          text NOT NULL,
    collected_at        timestamptz NOT NULL,
    confidence          numeric(4,3) NOT NULL,
    verification_status text NOT NULL,
    fields              text[] NOT NULL,
    "values"            jsonb NOT NULL,
    synthetic           boolean NOT NULL DEFAULT false,
    UNIQUE (tenant_id, company_id, source_code, source_ref)
);

CREATE TABLE discovery_jobs (
    tenant_id       uuid NOT NULL,
    idempotency_key text NOT NULL,
    job_id          uuid NOT NULL,
    status          text NOT NULL CHECK (status IN ('queued','running','completed','partial','failed')),
    input           jsonb NOT NULL,
    output          jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, idempotency_key)
);

CREATE TABLE dedupe_review_queue (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL,
    left_name  text NOT NULL,
    right_name text NOT NULL,
    country    char(2) NOT NULL,
    similarity numeric(4,3) NOT NULL,
    reason     text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, left_name, right_name, country)
);

CREATE TABLE events_outbox (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL,
    type       text NOT NULL,
    company_id uuid,
    payload    jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Row-level security: one policy per table, same shape everywhere.
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['companies','company_sources','discovery_jobs','dedupe_review_queue','events_outbox']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.tenant_id'')::uuid)'
      ' WITH CHECK (tenant_id = current_setting(''app.tenant_id'')::uuid)', t);
  END LOOP;
END $$;
