from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol

from pydantic import BaseModel, Field


class SourceRecord(BaseModel):
    source: str
    resource_id: str
    title: str
    content: str
    revision: str = "latest"
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    tags: set[str] = Field(default_factory=set)
    authoritative: bool = True


class SourceConnector(Protocol):
    source: str

    def fetch(self, resource_id: str) -> SourceRecord: ...


class UnknownConnectorError(KeyError):
    pass


class ConnectorRegistry:
    """Maps source names to read-only connector adapters."""

    def __init__(self, connectors: list[SourceConnector] | None = None):
        self._connectors: dict[str, SourceConnector] = {}
        for connector in connectors or []:
            self.register(connector)

    def register(self, connector: SourceConnector) -> None:
        if connector.source in self._connectors:
            raise ValueError(f"Connector already registered: {connector.source}")
        self._connectors[connector.source] = connector

    def get(self, source: str) -> SourceConnector:
        try:
            return self._connectors[source]
        except KeyError as exc:
            raise UnknownConnectorError(source) from exc

    def sources(self) -> list[str]:
        return sorted(self._connectors)
