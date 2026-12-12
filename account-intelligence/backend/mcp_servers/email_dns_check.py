"""MCP server: email-dns-check — the ONE real integration of the Account Intelligence agent.

Takes an email DOMAIN (never an address), looks up its MX records in public DNS and
reports whether the domain can receive mail. Keyless, read-only, sends no email.
Track B uses it as the 'MX' rung of the verification ladder.

Reserved test domains (RFC 2606 / RFC 6761: .example, .test, .invalid, .localhost,
example.com/.net/.org) are answered locally without a lookup: they are never real
mailboxes, and the sandbox verification provider decides for them.

Run:  python -m mcp_servers.email_dns_check     (stdio transport)
"""
from __future__ import annotations

import re

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

RESERVED_TLDS = {"example", "test", "invalid", "localhost"}
RESERVED_DOMAINS = {"example.com", "example.net", "example.org"}
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def normalise_domain(domain: str) -> str:
    d = (domain or "").strip().lower().rstrip(".")
    if "@" in d:
        raise ToolError("pass a domain, not an email address: the address never leaves the caller")
    try:
        d = d.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ToolError(f"invalid domain: {exc}") from exc
    if not _DOMAIN.match(d):
        raise ToolError(f"invalid domain: {domain!r}")
    return d


def is_reserved(domain: str) -> bool:
    return domain.rsplit(".", 1)[-1] in RESERVED_TLDS or any(
        domain == r or domain.endswith("." + r) for r in RESERVED_DOMAINS)


def lookup(domain: str, timeout: float = 5.0) -> dict:
    """Pure function behind the tool; importable for tests and the offline mock."""
    d = normalise_domain(domain)
    base = {"domain": d, "reserved_test_domain": False, "has_mx": False, "implicit_mx": False,
            "null_mx": False, "mx": [], "exists": True}
    if is_reserved(d):
        return {**base, "reserved_test_domain": True, "exists": False}

    import dns.exception
    import dns.resolver

    resolver = dns.resolver.Resolver()
    resolver.lifetime = timeout
    try:
        answer = resolver.resolve(d, "MX")
        records = sorted((r.preference, r.exchange.to_text().rstrip(".")) for r in answer)
        if len(records) == 1 and records[0][1] in ("", "."):
            return {**base, "null_mx": True}                     # RFC 7505: accepts no mail
        return {**base, "has_mx": True, "mx": [h for _, h in records]}
    except dns.resolver.NXDOMAIN:
        return {**base, "exists": False}
    except dns.resolver.NoAnswer:
        pass                                                      # no MX: try implicit MX (A/AAAA)
    except (dns.resolver.NoNameservers, dns.exception.Timeout) as exc:
        raise ToolError(f"DNS lookup temporarily unavailable: {type(exc).__name__}") from exc
    for rtype in ("A", "AAAA"):
        try:
            resolver.resolve(d, rtype)
            return {**base, "implicit_mx": True}
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
            continue
        except (dns.resolver.NoNameservers, dns.exception.Timeout) as exc:
            raise ToolError(f"DNS lookup temporarily unavailable: {type(exc).__name__}") from exc
    return base


server = MCPServer("email-dns-check")


@server.tool(name="email-dns-check",
             description="DNS MX lookup for an email domain. Input: domain only (never an address).")
def email_dns_check(domain: str) -> dict:
    return lookup(domain)


if __name__ == "__main__":
    server.run("stdio")
