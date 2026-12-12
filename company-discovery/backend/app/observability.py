"""Langfuse tracing (foundation component F4).

Wired into the template so no builder has to remember it. Traces feed the
Eval Card directly — latency, cost and tool success all come from here.
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any, Iterator

from .config import get_settings

try:  # optional at dev time
    from langfuse import Langfuse
except Exception:  # pragma: no cover
    Langfuse = None  # type: ignore[assignment]

_client: Any | None = None


def _get_client() -> Any | None:
    global _client
    settings = get_settings()
    if _client is None and Langfuse and settings.langfuse_secret_key:
        _client = Langfuse(
            host=settings.langfuse_host or None,
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
        )
    return _client


@contextmanager
def trace(name: str, **metadata: Any) -> Iterator[str]:
    """Yields a trace id; safe no-op when Langfuse is not configured."""
    trace_id = str(uuid.uuid4())
    client = _get_client()
    span = None
    if client:
        try:
            span = client.trace(id=trace_id, name=name, metadata=metadata)
        except Exception:
            span = None
    try:
        yield trace_id
    finally:
        if span:
            try:
                span.update(output={"completed": True})
            except Exception:
                pass
