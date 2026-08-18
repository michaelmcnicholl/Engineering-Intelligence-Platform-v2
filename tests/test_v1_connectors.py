from datetime import datetime, timezone

from engineering_intelligence.config import Settings
from engineering_intelligence.connectors.base import ConnectorRegistry, SourceRecord
from engineering_intelligence.domain.models import Classification, DocumentIn
from engineering_intelligence.ingestion.enrichment import SourceEnrichmentWorker
from engineering_intelligence.persistence.sqlite.store import SQLiteStore


class FakeKnowledgeConnector:
    source = "knowledge"

    def fetch(self, resource_id: str) -> SourceRecord:
        return SourceRecord(
            source=self.source,
            resource_id=resource_id,
            title="Approved retry guidance",
            content="Use exponential backoff with jitter.",
            revision="7",
            updated_at=datetime.now(timezone.utc),
            tags={"retries", "approved"},
        )


def test_enrichment_worker_uses_connector_registry_without_source_branching(tmp_path):
    store = SQLiteStore(str(tmp_path / "connectors.db"))
    repository = store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api",
            title="Orders API",
            content="Repository profile",
            allowed_groups={"orders"},
        )
    )
    assert repository
    store.queue_enrichment(
        "knowledge",
        "guide-17",
        "orders/api",
        {"orders"},
        Classification.INTERNAL,
    )
    settings = Settings(
        database_path=store.path,
        audit_hmac_key="connector-key",
        remote_source_acl_mode="repository",
    )
    result = SourceEnrichmentWorker(
        store,
        settings,
        connectors=ConnectorRegistry([FakeKnowledgeConnector()]),
    ).run_once()

    assert result == {"complete": 1, "failed": 0, "skipped": 0}
    documents = store.find_by_resource_ids(["guide-17"])
    assert documents[0].content == "Use exponential backoff with jitter."
