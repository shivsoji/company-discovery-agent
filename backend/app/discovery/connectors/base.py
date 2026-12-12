"""The connector interface every source implements."""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from typing import Any

from ..schemas import ICPCriteria, RawRecord


class Connector(ABC):
    code: str          # matches a key under discovery.sources in agent.yaml
    synthetic: bool = False

    def authenticate(self) -> None:
        """Raise if credentials are missing or rejected. Default: nothing to do."""

    @abstractmethod
    def capabilities(self) -> dict[str, Any]:
        """What this source can filter on server-side and which fields it returns."""

    @abstractmethod
    def search(self, criteria: ICPCriteria, countries: list[str], limit: int) -> Iterator[RawRecord]:
        """Yield records matching the criteria as closely as the source allows.
        The agent re-filters after normalising, so over-returning is safe;
        inventing values is not."""

    def fetch_detail(self, source_ref: str) -> RawRecord | None:
        """One record by the source's own id. Optional."""
        return None

    def as_tool(self, criteria: dict[str, Any], countries: list[str], limit: int = 500,
                **_: Any) -> dict[str, Any]:
        """The ToolRegistry entry point: plain JSON in, plain JSON out."""
        icp = ICPCriteria.model_validate(criteria)
        records = []
        for record in self.search(icp, countries, limit):
            records.append(record.model_dump(mode="json"))
            if len(records) >= limit:
                break
        return {"source_code": self.code, "records": records}
