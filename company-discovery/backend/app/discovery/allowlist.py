"""Allow-listed fetching (§2.1 day 4, §3.5). Every outbound URL passes here."""
from __future__ import annotations

from urllib.parse import urlsplit


class FetchNotAllowed(PermissionError):
    pass


def is_allowed(url: str, patterns: list[str]) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "https":
        return False
    host = (parts.hostname or "").lower()
    for pattern in patterns:
        pattern = pattern.lower()
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]):
                return True
        elif host == pattern:
            return True
    return False


def check(url: str, patterns: list[str]) -> None:
    if not is_allowed(url, patterns):
        raise FetchNotAllowed(f"{urlsplit(url).hostname} is not on the fetch allow-list")
