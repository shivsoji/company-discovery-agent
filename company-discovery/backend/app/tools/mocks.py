"""Mocked dependencies (Charter 12).

Realistic sample data, no side effects. Everything except your ONE real
integration lives here. Mocks must return the same shape as the real thing,
so swapping them later is a config change, not a rewrite.

Company Discovery: every connector is a tool with the same signature
    (criteria: dict, countries: list[str], limit: int) -> {"source_code", "records"}
The entry for the real integration (companies-house-read) is its OFFLINE
stand-in: the same Companies House mapping code run over API-shaped fixtures.
"""
from __future__ import annotations

from ..discovery.connectors.companies_house import CompaniesHouseFixture
from ..discovery.connectors.sandbox import SANDBOX_CONNECTORS

MOCK_TOOLS = {
    "companies-house-read": CompaniesHouseFixture().as_tool,
    "licensed-data-sandbox": SANDBOX_CONNECTORS["licensed_data"].as_tool,
    "mca-registry-export": SANDBOX_CONNECTORS["mca_registry_export"].as_tool,
    "acra-registry-export": SANDBOX_CONNECTORS["acra_registry_export"].as_tool,
    "uae-freezone-directory": SANDBOX_CONNECTORS["uae_freezone_directory"].as_tool,
    "web-directory-crawler": SANDBOX_CONNECTORS["web_directory"].as_tool,
}
