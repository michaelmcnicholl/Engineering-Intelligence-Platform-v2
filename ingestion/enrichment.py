from __future__ import annotations

from engineering_intelligence.config import Settings
from engineering_intelligence.connectors.adapters import (
    ConfluenceSourceConnector,
    JiraSourceConnector,
    ServiceNowIncidentConnector,
)
from engineering_intelligence.connectors.atlassian import AtlassianConnector
from engineering_intelligence.connectors.base import ConnectorRegistry, UnknownConnectorError
from engineering_intelligence.connectors.servicenow import ServiceNowConnector
from engineering_intelligence.connectors.text import adf_to_text, html_to_text
from engineering_intelligence.domain.models import DocumentIn, EdgeIn
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.persistence.interfaces import EnrichmentStore


class SourceEnrichmentWorker:
    """Enrich repository-discovered references through centrally held connectors."""

    def __init__(
        self,
        store: EnrichmentStore,
        settings: Settings,
        *,
        connectors: ConnectorRegistry | None = None,
    ):
        self.store = store
        self.settings = settings
        self.connectors = connectors or self._default_connectors(settings)

    @staticmethod
    def _default_connectors(settings: Settings) -> ConnectorRegistry:
        atlassian = AtlassianConnector(
            settings.jira_base_url,
            settings.confluence_base_url,
            settings.jira_email,
            settings.jira_api_token,
        )
        servicenow = ServiceNowConnector(
            settings.servicenow_base_url,
            settings.servicenow_token,
            settings.servicenow_username,
            settings.servicenow_password,
        )
        return ConnectorRegistry(
            [
                JiraSourceConnector(atlassian),
                ConfluenceSourceConnector(atlassian),
                ServiceNowIncidentConnector(servicenow),
            ]
        )

    def run_once(self, limit: int = 100) -> dict[str, int]:
        result = {"complete": 0, "failed": 0, "skipped": 0}
        memory = MemoryService(self.store, self.settings)
        for item in self.store.pending_enrichment(limit):
            try:
                connector = self.connectors.get(item["source"])
            except UnknownConnectorError:
                result["skipped"] += 1
                continue
            try:
                record = connector.fetch(item["resource_id"])
                document = self.store.upsert_document(
                    DocumentIn(
                        source=record.source,
                        resource_id=record.resource_id,
                        title=record.title,
                        content=record.content,
                        classification=item["classification"],
                        allowed_groups=self._effective_groups(item),
                        tags=record.tags,
                        revision=record.revision,
                        authoritative=record.authoritative,
                        updated_at=record.updated_at,
                    )
                )
                self._link_to_repository(document.id, item["repository_id"])
                memory.create_from_document(
                    source=document.source,
                    resource_id=document.resource_id,
                    revision=document.revision,
                    title=document.title,
                    content=document.content,
                    classification=document.classification,
                    allowed_groups=document.allowed_groups,
                    repository_ids={item["repository_id"]},
                    updated_at=document.updated_at,
                )
                self.store.complete_enrichment(
                    item["source"], item["resource_id"], item["repository_id"]
                )
                result["complete"] += 1
            except Exception as exc:  # worker records and retries source or adapter failures
                self.store.fail_enrichment(
                    item["source"], item["resource_id"], item["repository_id"], str(exc)
                )
                result["failed"] += 1
        return result

    def _effective_groups(self, item: dict) -> set[str]:
        if self.settings.remote_source_acl_mode.lower() == "repository":
            return set(item["allowed_groups"])
        return {f"acl-unresolved:{item['source']}:{item['resource_id']}"}

    def _link_to_repository(self, document_id: str, repository_id: str) -> None:
        repositories = self.store.find_by_resource_ids([f"repo:{repository_id}"])
        if repositories:
            self.store.add_edge(
                EdgeIn(
                    from_id=repositories[0].id,
                    relation="REFERENCES",
                    to_id=document_id,
                    confidence="DECLARED",
                )
            )


__all__ = ["SourceEnrichmentWorker", "adf_to_text", "html_to_text"]
