"""Evals run against a throwaway in-memory database.

Company Discovery is idempotent: a job that already ran is replayed from the
store. Against a long-lived dev database that would replay results produced by
older code and hide regressions, so the harness never shares the dev DB.
"""
import os

os.environ.setdefault("DISCOVERY_DB_PATH", ":memory:")
