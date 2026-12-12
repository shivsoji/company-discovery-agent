-- Account Intelligence (A2) — production schema for Postgres with row-level security.
-- Mirrors app/account/store.py (the SQLite sandbox). Every table carries tenant_id and
-- is protected by RLS on current_setting('app.tenant_id').
-- Track grants: role a2_research may write only Track A tables, a2_contacts only Track B
-- tables; neither may UPDATE/DELETE consent_records (append-only), and only the
-- platform role owns suppression_list and scheduled_messages.

CREATE TABLE crawl_pages (
  tenant_id text NOT NULL, company_id uuid NOT NULL, url text NOT NULL, type text NOT NULL,
  title text, published_at date, text text NOT NULL, quarantined jsonb NOT NULL DEFAULT '[]',
  fetched_at timestamptz NOT NULL, PRIMARY KEY (tenant_id, company_id, url));

-- Track A
CREATE TABLE chunks (
  tenant_id text NOT NULL, company_id uuid NOT NULL, chunk_id text NOT NULL, url text NOT NULL,
  title text, published_at date, text text NOT NULL, PRIMARY KEY (tenant_id, company_id, chunk_id));
CREATE TABLE company_intelligence (
  tenant_id text NOT NULL, company_id uuid NOT NULL, version int NOT NULL, run_id uuid NOT NULL,
  profile jsonb NOT NULL, report jsonb NOT NULL, eval jsonb NOT NULL, citations jsonb NOT NULL,
  confidence numeric(4,3) NOT NULL, prompt_version text NOT NULL, created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, company_id, version));
CREATE TABLE company_signals (
  tenant_id text NOT NULL, company_id uuid NOT NULL, version int NOT NULL, type text NOT NULL,
  summary text NOT NULL, source_url text NOT NULL, observed_at date, strength numeric(3,2) NOT NULL);
CREATE TABLE research_runs (
  tenant_id text NOT NULL, run_id uuid NOT NULL, company_id uuid NOT NULL, status text NOT NULL,
  attempts int NOT NULL, eval jsonb NOT NULL, created_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, run_id));

-- Track B (email and phone are application-encrypted; email_hash is HMAC-SHA256)
CREATE TABLE contacts (
  tenant_id text NOT NULL, id uuid NOT NULL, company_id uuid NOT NULL, name_key text NOT NULL,
  full_name text NOT NULL, title text NOT NULL, department text, seniority text, target_role text,
  title_confidence numeric(3,2), title_method text, email_encrypted text, email_hash text,
  email_masked text, phone_encrypted text, phone_masked text, jurisdiction text NOT NULL,
  email_status text NOT NULL, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, company_id, name_key));
CREATE TABLE contact_sources (
  tenant_id text NOT NULL, contact_id uuid NOT NULL, source_code text NOT NULL,
  source_ref text NOT NULL, source_url text NOT NULL, collected_at timestamptz NOT NULL,
  PRIMARY KEY (tenant_id, contact_id, source_code, source_ref));
CREATE TABLE contact_verifications (
  tenant_id text NOT NULL, contact_id uuid NOT NULL, email_hash text NOT NULL, method text NOT NULL,
  result text NOT NULL, provider_ref text, verified_at timestamptz NOT NULL);

-- Platform (consent + suppression)
CREATE TABLE consent_records (
  seq bigserial PRIMARY KEY, tenant_id text NOT NULL, email_hash text NOT NULL,
  status text NOT NULL CHECK (status IN ('granted','opted_out','withdrawn')), basis text,
  evidence text NOT NULL, recorded_at timestamptz NOT NULL);
CREATE TABLE suppression_list (
  tenant_id text NOT NULL, email_hash text NOT NULL, reason text NOT NULL,
  added_at timestamptz NOT NULL, PRIMARY KEY (tenant_id, email_hash));
CREATE TABLE scheduled_messages (
  tenant_id text NOT NULL, id uuid NOT NULL, email_hash text NOT NULL, status text NOT NULL,
  scheduled_for timestamptz NOT NULL, cancelled_reason text, PRIMARY KEY (tenant_id, id));

CREATE FUNCTION consent_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'consent_records is append-only'; END $$;
CREATE TRIGGER consent_no_update BEFORE UPDATE OR DELETE ON consent_records
  FOR EACH ROW EXECUTE FUNCTION consent_append_only();

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['crawl_pages','chunks','company_intelligence','company_signals',
      'research_runs','contacts','contact_sources','contact_verifications','consent_records',
      'suppression_list','scheduled_messages'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON %I
      USING (tenant_id = current_setting('app.tenant_id', true))
      WITH CHECK (tenant_id = current_setting('app.tenant_id', true))$p$, t);
  END LOOP;
END $$;

-- Track roles (separation of duties, §4.5)
CREATE ROLE a2_research NOLOGIN;
CREATE ROLE a2_contacts NOLOGIN;
GRANT SELECT ON crawl_pages TO a2_research, a2_contacts;
GRANT SELECT, INSERT, DELETE ON chunks TO a2_research;
GRANT SELECT, INSERT ON company_intelligence, company_signals, research_runs TO a2_research;
GRANT SELECT, INSERT, UPDATE ON contacts, contact_sources TO a2_contacts;
GRANT SELECT, INSERT ON contact_verifications TO a2_contacts;
GRANT SELECT ON consent_records, suppression_list TO a2_contacts;
