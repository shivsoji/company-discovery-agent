"""Connectors: one tiny, uniform class per source (§3.7). See README.md here."""
from .base import Connector
from .companies_house import CompaniesHouseConnector
from .sandbox import SANDBOX_CONNECTORS

__all__ = ["SANDBOX_CONNECTORS", "CompaniesHouseConnector", "Connector"]
