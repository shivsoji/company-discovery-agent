"""The ONE real integration: email-dns-check (MCP server, DNS MX lookups)."""
from __future__ import annotations

import json
import os

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers import email_dns_check as dns_mcp


def test_reserved_test_domains_are_answered_without_a_lookup(monkeypatch):
    import dns.resolver

    def boom(*a, **k):
        raise AssertionError("no DNS lookup expected for a reserved domain")
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", boom)
    for d in ("brightforge-precision.example", "foo.test", "example.com", "mail.example.org"):
        assert dns_mcp.lookup(d)["reserved_test_domain"] is True


@pytest.mark.parametrize("bad", ["ceo@acme.com", "not a domain", "-bad-.com", ""])
def test_only_domains_are_accepted(bad):
    with pytest.raises(ToolError):
        dns_mcp.normalise_domain(bad)


def test_idn_and_case_are_normalised():
    assert dns_mcp.normalise_domain("Mail.EXAMPLE.org.") == "mail.example.org"
    assert dns_mcp.normalise_domain("bücher.example") == "xn--bcher-kva.example"


class _MX:
    def __init__(self, pref, host):
        self.preference, self.exchange = pref, type("N", (), {"to_text": lambda s: host})()


def test_mx_answers_are_interpreted(monkeypatch):
    import dns.resolver

    answers = {
        ("acme.com", "MX"): [_MX(20, "mx2.acme.com."), _MX(10, "mx1.acme.com.")],
        ("nullmx.com", "MX"): [_MX(0, ".")],
        ("gone.com", "MX"): dns.resolver.NXDOMAIN(),
        ("webonly.com", "MX"): dns.resolver.NoAnswer(),
        ("webonly.com", "A"): ["93.184.216.34"],
        ("slow.com", "MX"): dns.resolver.LifetimeTimeout(timeout=5, errors=[]),
    }

    def fake(self, name, rtype):
        a = answers.get((name, rtype), dns.resolver.NoAnswer())
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", fake)
    assert dns_mcp.lookup("acme.com")["mx"] == ["mx1.acme.com", "mx2.acme.com"]
    assert dns_mcp.lookup("nullmx.com")["null_mx"] is True
    assert dns_mcp.lookup("gone.com")["exists"] is False
    assert dns_mcp.lookup("webonly.com")["implicit_mx"] is True
    with pytest.raises(ToolError, match="temporarily unavailable"):
        dns_mcp.lookup("slow.com")


async def test_tool_over_mcp_in_process():
    from mcp import Client

    async with Client(dns_mcp.server) as client:
        tools = await client.list_tools()
        assert [t.name for t in tools.tools] == ["email-dns-check"]
        result = await client.call_tool("email-dns-check", {"domain": "dunehealth.example"})
        data = result.structured_content
        if data is None:
            data = json.loads("".join(getattr(c, "text", "") for c in result.content))
        data = data.get("result", data)
        assert data["reserved_test_domain"] is True and not result.is_error
        bad = await client.call_tool("email-dns-check", {"domain": "a@b.com"})
        assert bad.is_error


def test_registry_calls_the_server_over_stdio():
    """The live path: a real subprocess speaking MCP over stdio (no network needed)."""
    from app.config import get_spec
    from app.tools.registry import _call_mcp_stdio

    tool = get_spec().tools.real[0]
    assert tool.name == "email-dns-check"
    data = _call_mcp_stdio(tool, {"domain": "merlionfreight.example"})
    assert data["reserved_test_domain"] is True


@pytest.mark.skipif(not os.getenv("RUN_NETWORK_TESTS"), reason="set RUN_NETWORK_TESTS=1 for real DNS")
def test_real_dns_lookup():
    gmail = dns_mcp.lookup("gmail.com")
    assert gmail["has_mx"] and any("google" in h for h in gmail["mx"])
    assert dns_mcp.lookup("this-domain-does-not-exist-a2-sandbox.com")["exists"] is False
