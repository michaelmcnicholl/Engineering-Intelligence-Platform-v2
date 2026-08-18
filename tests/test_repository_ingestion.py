from __future__ import annotations

from datetime import datetime, timezone

from engineering_intelligence.domain.models import Principal
from engineering_intelligence.ingestion.repositories import ingest_repository_snapshot
from engineering_intelligence.persistence.sqlite.store import SQLiteStore
from engineering_intelligence.scanner.bundle import partition_snapshot


def _snapshot() -> dict:
    return {
        "schema_version": "1.0",
        "snapshot_id": "snapshot-1",
        "scanner_version": "0.2.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "repository": {
            "repository_id": "payments/api",
            "commit": "abc123",
            "classification": "CONFIDENTIAL",
            "allowed_groups": ["payments"],
        },
        "chunks": [
            {
                "resource_id": "repo:payments/api",
                "path": "",
                "title": "Repository",
                "kind": "repository",
                "language": "metadata",
                "content": "payments repository",
                "classification": "CONFIDENTIAL",
                "allowed_groups": ["payments"],
                "revision": "abc123",
            },
            {
                "resource_id": "repo:payments/api:payment.py#validate",
                "path": "payment.py",
                "title": "validate",
                "kind": "function",
                "language": "python",
                "content": "def validate(): pass",
                "classification": "CONFIDENTIAL",
                "allowed_groups": ["payments"],
                "revision": "abc123",
            },
            {
                "resource_id": "repo:payments/api:payment.py#authorise",
                "path": "payment.py",
                "title": "authorise",
                "kind": "function",
                "language": "python",
                "content": "def authorise(): pass",
                "classification": "CONFIDENTIAL",
                "allowed_groups": ["payments"],
                "revision": "abc123",
            },
        ],
        "edges": [
            {
                "from_resource_id": "repo:payments/api",
                "relation": "CONTAINS",
                "to_resource_id": "repo:payments/api:payment.py#authorise",
                "confidence": "DECLARED",
            }
        ],
        "deleted_resources": [],
        "source_references": {"jira_keys": ["PAY-123"], "confluence_page_ids": []},
        "scan_statistics": {"chunks": 2},
    }


def test_segmented_snapshot_ingestion_and_access_control(tmp_path):
    store = SQLiteStore(str(tmp_path / "context.db"))
    segments = partition_snapshot(_snapshot(), max_chunks=1, max_raw_bytes=100)
    assert len(segments) == 2
    receipts = [
        ingest_repository_snapshot(
            store,
            segment,
            bundle_hash=f"hash-{index}",
            max_chunks=100,
        )
        for index, segment in enumerate(segments)
    ]
    assert receipts[-1]["complete"] is True
    assert store.snapshot_exists("snapshot-1")
    authorised = Principal(user_id="dev", groups={"payments"}, scopes={"context:read"})
    unauthorised = Principal(user_id="dev", groups={"mortgages"}, scopes={"context:read"})
    assert any(doc.resource_id.endswith("#authorise") for doc in store.accessible(authorised))
    assert store.accessible(unauthorised) == []
    pending = store.pending_enrichment()
    assert pending[0]["resource_id"] == "PAY-123"


def test_central_repository_policy_overrides_untrusted_bundle_groups(tmp_path):
    store = SQLiteStore(str(tmp_path / "policy.db"))
    snapshot = _snapshot()
    snapshot["snapshot_id"] = "policy-snapshot"
    snapshot["repository"]["allowed_groups"] = ["untrusted-group"]
    for chunk in snapshot["chunks"]:
        chunk["allowed_groups"] = ["untrusted-group"]
    ingest_repository_snapshot(
        store,
        snapshot,
        bundle_hash="policy-hash",
        max_chunks=100,
        repository_policy={
            "payments/api": {
                "classification": "RESTRICTED",
                "allowed_groups": ["payments"],
                "enabled": True,
            }
        },
        require_registered_repository=True,
        queue_remote_enrichment=False,
    )
    trusted = Principal(user_id="dev", groups={"payments"}, scopes={"context:read"})
    untrusted = Principal(user_id="dev", groups={"untrusted-group"}, scopes={"context:read"})
    assert store.accessible(untrusted) == []
    assert all(doc.classification.value == "RESTRICTED" for doc in store.accessible(trusted))
