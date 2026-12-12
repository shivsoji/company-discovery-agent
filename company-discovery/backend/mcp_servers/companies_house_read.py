"""MCP server: read-only UK Companies House search (the agent's ONE real integration).

Run by the ToolRegistry over stdio in live mode:
    python -m mcp_servers.companies_house_read
Needs COMPANIES_HOUSE_API_KEY (environment or backend/.env). Stdout is the MCP
channel, so nothing in this process may print to it.
"""
from __future__ import annotations

from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.discovery.connectors.companies_house import CompaniesHouseConnector

server = MCPServer(
    "companies-house-read",
    instructions="Read-only UK Companies House advanced company search. Returns registry facts only.",
)


@server.tool(
    name="companies-house-read",
    description=(
        "Search active UK companies on Companies House by ICP criteria (industries via SIC, "
        "founded range, city, keyword). Returns RawRecord dicts with source URLs."
    ),
)
def companies_house_read(
    criteria: dict[str, Any], countries: list[str], limit: int = 500
) -> dict[str, Any]:
    try:
        return CompaniesHouseConnector().as_tool(criteria=criteria, countries=countries, limit=limit)
    except (PermissionError, RuntimeError, httpx.HTTPError) as exc:
        # Expected failures (no key, rejected key, API down): tell the caller why.
        # Anything else stays a generic crash, with details only in the server log.
        raise ToolError(str(exc)) from exc


if __name__ == "__main__":
    server.run("stdio")
