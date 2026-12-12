"""Tenant-scoped persistence for discovery.

Sandbox implementation on SQLite (stdlib, zero setup) so the agent runs from a
clean checkout and in CI. Every statement is scoped by tenant_id, and a store
cannot be constructed without one (§3.1 MUST NOT: run without a tenant context).

In GrowthOS this maps 1:1 onto Postgres with row-level security; see
db/schema.postgres.sql. There, `SET app.tenant_id` and the RLS policy enforce
what the WHERE clauses below enforce here.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    domain TEXT,
    country TEXT NOT NULL,
    city TEXT,
    industry_id TEXT,
    founded_year INTEGER,
    employee_band TEXT,
    revenue_band TEXT,
    website TEXT,
    registry_id TEXT,
    confidence REAL NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_companies_domain ON companies (tenant_id, domain);
CREATE INDEX IF NOT EXISTS ix_companies_name ON companies (tenant_id, country, name_key);

CREATE TABLE IF NOT EXISTS company_sources (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    company_id TEXT NOT NULL REFERENCES companies(id),
    source_code TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_ref TEXT NOT NULL,
    source_url TEXT NOT NULL,
    collected_at TEXT NOT NULL,
    confidence REAL NOT NULL,
    verification_status TEXT NOT NULL,
    fields_json TEXT NOT NULL,
    values_json TEXT NOT NULL,
    synthetic INTEGER NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, company_id, source_code, source_ref)
);

CREATE TABLE IF NOT EXISTS discovery_jobs (
    tenant_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    job_id TEXT NOT NULL,
    status TEXT NOT NULL,
    input_json TEXT NOT NULL,
    output_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS dedupe_review_queue (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    left_name TEXT NOT NULL,
    right_name TEXT NOT NULL,
    country TEXT NOT NULL,
    similarity REAL NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (tenant_id, left_name, right_name, country)
);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    type TEXT NOT NULL,
    company_id TEXT,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

_COMPANY_COLS = (
    "id", "name", "name_key", "domain", "country", "city", "industry_id", "founded_year",
    "employee_band", "revenue_band", "website", "registry_id", "confidence", "status",
)

_connections: dict[str, sqlite3.Connection] = {}
_lock = threading.RLock()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def connect(path: str) -> sqlite3.Connection:
    """One shared connection per database path (SQLite serialises writes anyway)."""
    with _lock:
        conn = _connections.get(path)
        if conn is None:
            if path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(_SCHEMA)
            _connections[path] = conn
        return conn


class TenantStore:
    def __init__(self, conn: sqlite3.Connection, tenant_id: str) -> None:
        if not tenant_id or not tenant_id.strip():
            raise PermissionError("Discovery cannot run without a tenant context")
        self.conn = conn
        self.tenant_id = tenant_id

    # --- transactions -----------------------------------------------------------
    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Company rows and their provenance commit together or not at all."""
        with _lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    # --- jobs -------------------------------------------------------------------
    def get_job(self, key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM discovery_jobs WHERE tenant_id = ? AND idempotency_key = ?",
            (self.tenant_id, key),
        ).fetchone()
        return dict(row) if row else None

    def start_job(self, key: str, job_id: str, input_json: str) -> None:
        now = _now()
        with _lock:
            self.conn.execute(
                "INSERT INTO discovery_jobs (tenant_id, idempotency_key, job_id, status, input_json,"
                " created_at, updated_at) VALUES (?, ?, ?, 'running', ?, ?, ?)"
                " ON CONFLICT (tenant_id, idempotency_key) DO UPDATE SET"
                " job_id = excluded.job_id, status = 'running', updated_at = excluded.updated_at",
                (self.tenant_id, key, job_id, input_json, now, now),
            )

    def finish_job(self, key: str, status: str, output_json: str) -> None:
        self.conn.execute(
            "UPDATE discovery_jobs SET status = ?, output_json = ?, updated_at = ?"
            " WHERE tenant_id = ? AND idempotency_key = ?",
            (status, output_json, _now(), self.tenant_id, key),
        )

    # --- companies --------------------------------------------------------------
    def candidates(self, countries: set[str], domains: set[str]) -> list[dict[str, Any]]:
        """Existing companies that could match this batch (dedupe lookups)."""
        rows: dict[str, dict[str, Any]] = {}
        if countries:
            marks = ",".join("?" * len(countries))
            for row in self.conn.execute(
                f"SELECT * FROM companies WHERE tenant_id = ? AND country IN ({marks})",
                (self.tenant_id, *countries),
            ):
                rows[row["id"]] = dict(row)
        if domains:
            marks = ",".join("?" * len(domains))
            for row in self.conn.execute(
                f"SELECT * FROM companies WHERE tenant_id = ? AND domain IN ({marks})",
                (self.tenant_id, *domains),
            ):
                rows[row["id"]] = dict(row)
        return list(rows.values())

    def sources_for(self, company_id: str) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM company_sources WHERE tenant_id = ? AND company_id = ?",
                (self.tenant_id, company_id),
            )
        ]

    def insert_company(self, values: dict[str, Any]) -> None:
        now = _now()
        cols = ", ".join(_COMPANY_COLS)
        marks = ", ".join("?" * len(_COMPANY_COLS))
        self.conn.execute(
            f"INSERT INTO companies (tenant_id, {cols}, created_at, updated_at)"
            f" VALUES (?, {marks}, ?, ?)",
            (self.tenant_id, *(values.get(c) for c in _COMPANY_COLS), now, now),
        )

    def update_company(self, company_id: str, values: dict[str, Any]) -> None:
        cols = [c for c in _COMPANY_COLS if c != "id"]
        sets = ", ".join(f"{c} = ?" for c in cols)
        self.conn.execute(
            f"UPDATE companies SET {sets}, updated_at = ? WHERE tenant_id = ? AND id = ?",
            (*(values.get(c) for c in cols), _now(), self.tenant_id, company_id),
        )

    def upsert_source(self, row: dict[str, Any]) -> bool:
        """True when a new provenance row was written. Re-runs are no-ops."""
        cur = self.conn.execute(
            "INSERT INTO company_sources (id, tenant_id, company_id, source_code, source_type,"
            " source_ref, source_url, collected_at, confidence, verification_status, fields_json,"
            " values_json, synthetic) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (tenant_id, company_id, source_code, source_ref) DO NOTHING",
            (
                str(uuid.uuid4()), self.tenant_id, row["company_id"], row["source_code"],
                row["source_type"], row["source_ref"], row["source_url"], row["collected_at"],
                row["confidence"], row["verification_status"], json.dumps(row["fields"]),
                json.dumps(row["values"], default=str), int(row["synthetic"]),
            ),
        )
        return cur.rowcount == 1

    def add_review(self, left: str, right: str, country: str, similarity: float, reason: str) -> None:
        a, b = sorted([left, right])
        self.conn.execute(
            "INSERT INTO dedupe_review_queue (id, tenant_id, left_name, right_name, country,"
            " similarity, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (tenant_id, left_name, right_name, country) DO NOTHING",
            (str(uuid.uuid4()), self.tenant_id, a, b, country, similarity, reason, _now()),
        )

    def emit(self, event_type: str, company_id: str | None, payload: dict[str, Any]) -> None:
        """Outbox row; the platform relays it to the event bus."""
        self.conn.execute(
            "INSERT INTO events (id, tenant_id, type, company_id, payload_json, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), self.tenant_id, event_type, company_id,
             json.dumps(payload, default=str), _now()),
        )

    # --- read-side helpers (tests, metrics) ------------------------------------
    def count(self, table: str) -> int:
        if table not in {"companies", "company_sources", "events", "dedupe_review_queue"}:
            raise ValueError(table)
        return self.conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE tenant_id = ?", (self.tenant_id,)
        ).fetchone()[0]

    def companies(self) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self.conn.execute(
                "SELECT * FROM companies WHERE tenant_id = ? ORDER BY name", (self.tenant_id,)
            )
        ]

    def mark_verified(self, company_id: str) -> None:
        """Data-steward action (verification queue). Not called by the agent."""
        self.conn.execute(
            "UPDATE companies SET status = 'verified', updated_at = ? WHERE tenant_id = ? AND id = ?",
            (_now(), self.tenant_id, company_id),
        )
