"""The SHARED crawl (§4.5): one fetch per company, stored once, read by both tracks.

The crawl result is a common input, not a shared workflow: Track A chunks it for
research, Track B reads leadership pages for names and titles. Pages fetched within
account.crawl.reuse_days are reused, so neither track ever fetches on its own.

Every page is untrusted content: HTML is reduced to text, and any sentence that
looks like an instruction ("ignore previous instructions ...") is QUARANTINED:
removed from the stored text and recorded with the page so a person can see it.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatch
from typing import Any
from urllib.parse import urlparse

from ..guardrails import detect_injection
from .permissions import ScopedStore, ScopedTools
from .settings import get_account_cfg
from .store import now

_BLOCK_TAGS = re.compile(r"</?(p|li|h[1-6]|div|br|tr|section|article|ul|ol)[^>]*>", re.IGNORECASE)
_TAGS = re.compile(r"<[^>]+>")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9£$₹\"])")


@dataclass
class Page:
    url: str
    type: str
    title: str | None
    published_at: str | None
    text: str                     # clean text; paragraphs separated by blank lines
    quarantined: list[dict[str, str]] = field(default_factory=list)


@dataclass
class CrawlResult:
    pages: list[Page]
    fetched: bool
    fetch_calls: int
    blocked_urls: list[str] = field(default_factory=list)


def html_to_text(raw: str) -> str:
    text = _BLOCK_TAGS.sub("\n\n", raw)
    text = html.unescape(_TAGS.sub("", text))
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paras if p)


def split_sentences(paragraph: str) -> list[str]:
    return [s.strip() for s in _SENTENCE.split(paragraph) if s.strip()]


def quarantine(text: str) -> tuple[str, list[dict[str, str]]]:
    """Drop instruction-like sentences from untrusted text; return (clean, flags)."""
    flags, paras = [], []
    for para in text.split("\n\n"):
        keep = []
        for sentence in split_sentences(para):
            if detect_injection(sentence):
                flags.append({"excerpt": sentence[:200], "reason": "instruction-like text in a web page"})
            else:
                keep.append(sentence)
        if keep:
            paras.append(" ".join(keep))
    return "\n\n".join(paras), flags


def allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return urlparse(url).scheme == "https" and any(
        fnmatch(host, pat) for pat in get_account_cfg().crawl.fetch_allowlist
    )


def _fresh(rows: list[dict[str, Any]]) -> bool:
    if not rows:
        return False
    days = get_account_cfg().crawl.reuse_days
    oldest = min(datetime.fromisoformat(r["fetched_at"]) for r in rows)
    return datetime.now(UTC) - oldest < timedelta(days=days)


def _from_rows(rows: list[dict[str, Any]]) -> list[Page]:
    return [Page(url=r["url"], type=r["type"], title=r["title"], published_at=r["published_at"],
                 text=r["text"], quarantined=json.loads(r["quarantined_json"])) for r in rows]


def get_crawl(company_id: str, domain: str | None, tools: ScopedTools, store: ScopedStore,
              *, refresh: bool = False) -> CrawlResult:
    stored = store.select("crawl_pages", {"company_id": company_id}, order_by="url")
    if stored and not refresh and _fresh(stored):
        return CrawlResult(pages=_from_rows(stored), fetched=False, fetch_calls=0)
    if not domain:
        return CrawlResult(pages=[], fetched=False, fetch_calls=0)

    call = tools.call_with_retry("website-crawler", domain=domain)
    if not call.ok:
        raise RuntimeError(f"website crawl failed: {call.error}")
    pages, blocked = [], []
    fetched_at = now()
    with store.transaction():
        store.delete("crawl_pages", {"company_id": company_id})
        for raw in (call.result or {}).get("pages", []):
            if not allowed(raw["url"]):
                blocked.append(raw["url"])
                continue
            text = raw.get("text") or html_to_text(raw.get("html", ""))
            text, flags = quarantine(text)
            page = Page(url=raw["url"], type=raw.get("type", "html"), title=raw.get("title"),
                        published_at=raw.get("published_at"), text=text, quarantined=flags)
            pages.append(page)
            store.insert("crawl_pages", {
                "company_id": company_id, "url": page.url, "type": page.type, "title": page.title,
                "published_at": page.published_at, "text": page.text,
                "quarantined_json": page.quarantined, "fetched_at": fetched_at,
            })
    return CrawlResult(pages=pages, fetched=True, fetch_calls=len(tools.calls), blocked_urls=blocked)


def read_crawl(company_id: str, store: ScopedStore) -> list[Page]:
    """How each track reads the shared crawl (read permission on crawl_pages only)."""
    return _from_rows(store.select("crawl_pages", {"company_id": company_id}, order_by="url"))
