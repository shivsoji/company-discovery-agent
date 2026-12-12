"""Track separation (§4.5): each track gets ONLY its own tools and tables.

  ScopedTools  - wraps the template ToolRegistry; a tool not on the track's list is refused
                 (and the refusal is recorded like any failed call)
  ScopedStore  - wraps the Store; writes outside the track's 'writes' list raise
Both read their allow-lists from agent.yaml account.tracks, so the static test and the
runtime use the same source of truth. Neither track has a send tool, and none exists.
"""
from __future__ import annotations

import time
from typing import Any

from ..tools.registry import ToolCall, ToolRegistry
from .settings import TrackCfg
from .store import Store


class TrackPermissionError(PermissionError):
    pass


class TransientToolError(RuntimeError):
    """A tool failure worth retrying (timeouts, 5xx, provider hiccups)."""


class ScopedTools:
    def __init__(self, registry: ToolRegistry, track: str, cfg: TrackCfg) -> None:
        self.registry, self.track, self.cfg = registry, track, cfg
        self.calls: list[ToolCall] = []

    def call(self, name: str, **kwargs: Any) -> ToolCall:
        if name not in self.cfg.tools:
            raise TrackPermissionError(f"track '{self.track}' may not call tool '{name}'")
        call = self.registry.call(name, **kwargs)
        self.calls.append(call)
        return call

    def call_with_retry(self, name: str, **kwargs: Any) -> ToolCall:
        """Retries transient failures with exponential backoff (track retry policy)."""
        policy = self.cfg.retries
        call = self.call(name, **kwargs)
        attempt = 1
        while not call.ok and attempt < policy.max_attempts and _transient(call.error):
            time.sleep(policy.backoff_seconds * (2 ** (attempt - 1)))
            attempt += 1
            call = self.call(name, **kwargs)
        return call


def _transient(error: str | None) -> bool:
    text = (error or "").lower()
    return any(w in text for w in ("timeout", "temporar", "unavailable", "503", "429", "rate limit"))


class ScopedStore:
    def __init__(self, store: Store, tenant_id: str, track: str, cfg: TrackCfg) -> None:
        self._store, self.tenant_id, self.track, self.cfg = store, tenant_id, track, cfg

    def _can_write(self, table: str) -> None:
        if table not in self.cfg.writes:
            raise TrackPermissionError(f"track '{self.track}' may not write table '{table}'")

    def _can_read(self, table: str) -> None:
        if table not in set(self.cfg.reads) | set(self.cfg.writes):
            raise TrackPermissionError(f"track '{self.track}' may not read table '{table}'")

    def insert(self, table: str, row: dict[str, Any], *, upsert: bool = False) -> None:
        self._can_write(table)
        self._store.insert(table, self.tenant_id, row, upsert=upsert)

    def update(self, table: str, where: dict[str, Any], values: dict[str, Any]) -> int:
        self._can_write(table)
        return self._store.update(table, self.tenant_id, where, values)

    def delete(self, table: str, where: dict[str, Any]) -> int:
        self._can_write(table)
        return self._store.delete(table, self.tenant_id, where)

    def select(self, table: str, where: dict[str, Any] | None = None,
               order_by: str | None = None) -> list[dict[str, Any]]:
        self._can_read(table)
        return self._store.select(table, self.tenant_id, where, order_by)

    def transaction(self):
        return self._store.transaction()
