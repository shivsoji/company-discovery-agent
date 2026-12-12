"""A2 sandbox store (SQLite). Every row carries tenant_id; every query filters on it.

Tables by owner (see agent.yaml account.tracks, enforced by permissions.ScopedStore):
  shared crawl  crawl_pages
  Track A       chunks, company_intelligence (versioned, never overwritten),
                company_signals, research_runs
  Track B       contacts, contact_sources, contact_verifications (history),
                consent_records (APPEND-ONLY, enforced by triggers)
  platform      suppression_list, scheduled_messages  (the suppression service, not A2)
Production uses Postgres with RLS on tenant_id. The DDL mirrors this file.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS crawl_pages (
  tenant_id TEXT NOT NULL, company_id TEXT NOT NULL, url TEXT NOT NULL,
  type TEXT NOT NULL, title TEXT, published_at TEXT, text TEXT NOT NULL,
  quarantined_json TEXT NOT NULL DEFAULT '[]', fetched_at TEXT NOT NULL,
  PRIMARY KEY (tenant_id, company_id, url));
CREATE TABLE IF NOT EXISTS chunks (
  tenant_id TEXT NOT NULL, company_id TEXT NOT NULL, chunk_id TEXT NOT NULL,
  url TEXT NOT NULL, title TEXT, published_at TEXT, text TEXT NOT NULL,
  PRIMARY KEY (tenant_id, company_id, chunk_id));
CREATE TABLE IF NOT EXISTS company_intelligence (
  tenant_id TEXT NOT NULL, company_id TEXT NOT NULL, version INTEGER NOT NULL,
  run_id TEXT NOT NULL, profile_json TEXT NOT NULL, report_json TEXT NOT NULL,
  eval_json TEXT NOT NULL, citations_json TEXT NOT NULL, confidence REAL NOT NULL,
  prompt_version TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY (tenant_id, company_id, version));
CREATE TABLE IF NOT EXISTS company_signals (
  tenant_id TEXT NOT NULL, company_id TEXT NOT NULL, version INTEGER NOT NULL,
  type TEXT NOT NULL, summary TEXT NOT NULL, source_url TEXT NOT NULL,
  observed_at TEXT, strength REAL NOT NULL);
CREATE TABLE IF NOT EXISTS research_runs (
  run_id TEXT NOT NULL, tenant_id TEXT NOT NULL, company_id TEXT NOT NULL,
  status TEXT NOT NULL, attempts INTEGER NOT NULL, eval_json TEXT NOT NULL,
  created_at TEXT NOT NULL, PRIMARY KEY (tenant_id, run_id));
CREATE TABLE IF NOT EXISTS contacts (
  tenant_id TEXT NOT NULL, id TEXT NOT NULL, company_id TEXT NOT NULL,
  name_key TEXT NOT NULL, full_name TEXT NOT NULL, title TEXT NOT NULL,
  department TEXT, seniority TEXT, target_role TEXT, title_confidence REAL,
  title_method TEXT, email_encrypted TEXT, email_hash TEXT, email_masked TEXT,
  phone_encrypted TEXT, phone_masked TEXT, jurisdiction TEXT NOT NULL,
  email_status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, company_id, name_key));
CREATE TABLE IF NOT EXISTS contact_sources (
  tenant_id TEXT NOT NULL, contact_id TEXT NOT NULL, source_code TEXT NOT NULL,
  source_ref TEXT NOT NULL, source_url TEXT NOT NULL, collected_at TEXT NOT NULL,
  PRIMARY KEY (tenant_id, contact_id, source_code, source_ref));
CREATE TABLE IF NOT EXISTS contact_verifications (
  tenant_id TEXT NOT NULL, contact_id TEXT NOT NULL, email_hash TEXT NOT NULL,
  method TEXT NOT NULL, result TEXT NOT NULL, provider_ref TEXT, verified_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS consent_records (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL, email_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('granted','opted_out','withdrawn')),
  basis TEXT, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS consent_no_update BEFORE UPDATE ON consent_records
  BEGIN SELECT RAISE(ABORT, 'consent_records is append-only'); END;
CREATE TRIGGER IF NOT EXISTS consent_no_delete BEFORE DELETE ON consent_records
  BEGIN SELECT RAISE(ABORT, 'consent_records is append-only'); END;
CREATE TABLE IF NOT EXISTS suppression_list (
  tenant_id TEXT NOT NULL, email_hash TEXT NOT NULL, reason TEXT NOT NULL,
  added_at TEXT NOT NULL, PRIMARY KEY (tenant_id, email_hash));
CREATE TABLE IF NOT EXISTS scheduled_messages (
  tenant_id TEXT NOT NULL, id TEXT NOT NULL, email_hash TEXT NOT NULL,
  status TEXT NOT NULL, scheduled_for TEXT NOT NULL, cancelled_reason TEXT,
  PRIMARY KEY (tenant_id, id));
"""

TABLES = ["crawl_pages", "chunks", "company_intelligence", "company_signals", "research_runs",
          "contacts", "contact_sources", "contact_verifications", "consent_records",
          "suppression_list", "scheduled_messages"]


def now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    """Low-level, tenant-scoped access. Tracks never get this object directly:
    they get a permissions.ScopedStore that only exposes their own tables."""

    def __init__(self, path: str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()        # tracks run in parallel threads
        self._cols = {t: [r[1] for r in self.conn.execute(f"PRAGMA table_info({t})")]
                      for t in TABLES}

    def _check(self, table: str, cols: list[str]) -> None:
        if table not in self._cols:
            raise ValueError(f"unknown table {table}")
        bad = [c for c in cols if c not in self._cols[table]]
        if bad:
            raise ValueError(f"unknown column(s) {bad} in {table}")

    def insert(self, table: str, tenant_id: str, row: dict[str, Any], *, upsert: bool = False) -> None:
        row = {**row, "tenant_id": tenant_id}
        row = {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in row.items()}
        self._check(table, list(row))
        verb = "INSERT OR REPLACE" if upsert else "INSERT"
        sql = f"{verb} INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})"
        with self.lock:
            self.conn.execute(sql, list(row.values()))

    def update(self, table: str, tenant_id: str, where: dict[str, Any], values: dict[str, Any]) -> int:
        self._check(table, list(where) + list(values))
        sets = ", ".join(f"{k} = ?" for k in values)
        conds = " AND ".join(["tenant_id = ?"] + [f"{k} = ?" for k in where])
        with self.lock:
            cur = self.conn.execute(f"UPDATE {table} SET {sets} WHERE {conds}",
                                    [*values.values(), tenant_id, *where.values()])
        return cur.rowcount

    def delete(self, table: str, tenant_id: str, where: dict[str, Any]) -> int:
        self._check(table, list(where))
        conds = " AND ".join(["tenant_id = ?"] + [f"{k} = ?" for k in where])
        with self.lock:
            return self.conn.execute(f"DELETE FROM {table} WHERE {conds}",
                                     [tenant_id, *where.values()]).rowcount

    def select(self, table: str, tenant_id: str, where: dict[str, Any] | None = None,
               order_by: str | None = None) -> list[dict[str, Any]]:
        where = where or {}
        self._check(table, list(where) + ([order_by.split()[0]] if order_by else []))
        conds = " AND ".join(["tenant_id = ?"] + [f"{k} = ?" for k in where])
        sql = f"SELECT * FROM {table} WHERE {conds}"
        if order_by:
            col, *direction = order_by.split()
            sql += f" ORDER BY {col} {'DESC' if direction and direction[0].upper() == 'DESC' else 'ASC'}"
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, [tenant_id, *where.values()])]

    def transaction(self):
        return _Tx(self)


class _Tx:
    def __init__(self, store: Store) -> None:
        self.store = store

    def __enter__(self):
        self.store.lock.acquire()
        self.store.conn.execute("BEGIN")
        return self.store

    def __exit__(self, exc_type, *_):
        try:
            self.store.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.store.lock.release()
        return False


_STORES: dict[str, Store] = {}


def open_store(path: str) -> Store:
    """One connection per path per process (":memory:" stays alive between runs)."""
    if path not in _STORES:
        _STORES[path] = Store(path)
    return _STORES[path]
