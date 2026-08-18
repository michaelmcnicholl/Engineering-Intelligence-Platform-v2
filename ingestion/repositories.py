from __future__ import annotations

import re
from datetime import datetime

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import Classification, DocumentIn, EdgeIn, MemoryStatus
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.persistence.interfaces import RepositoryIngestionStore


class SnapshotValidationError(ValueError):
    pass


def _classification(value: str) -> Classification:
    try:
        result = Classification(value)
    except ValueError as exc:
        raise SnapshotValidationError(f"Unsupported classification: {value}") from exc
    if result == Classification.PROHIBITED:
        raise SnapshotValidationError("Repository scanner cannot publish PROHIBITED content")
    return result


def validate_snapshot(snapshot: dict, max_chunks: int) -> None:
    required = {"schema_version", "snapshot_id", "generated_at", "repository", "chunks"}
    missing = sorted(required - snapshot.keys())
    if missing:
        raise SnapshotValidationError(f"Snapshot is missing fields: {', '.join(missing)}")
    if snapshot["schema_version"] != "1.0":
        raise SnapshotValidationError("Unsupported snapshot schema version")
    if not isinstance(snapshot["chunks"], list) or len(snapshot["chunks"]) > max_chunks:
        raise SnapshotValidationError("Snapshot chunk count exceeds the configured limit")
    repository = snapshot["repository"]
    if not isinstance(repository, dict) or not repository.get("repository_id") or not repository.get("commit"):
        raise SnapshotValidationError("Repository identity and commit are required")


def ingest_repository_snapshot(
    store: RepositoryIngestionStore,
    snapshot: dict,
    *,
    bundle_hash: str,
    max_chunks: int,
    repository_policy: dict | None = None,
    require_registered_repository: bool = False,
    queue_remote_enrichment: bool = True,
    settings: Settings | None = None,
) -> dict:
    validate_snapshot(snapshot, max_chunks)
    snapshot_id = str(snapshot["snapshot_id"])
    segment_index = int(snapshot.get("segment_index", 0))
    segment_count = int(snapshot.get("segment_count", 1))
    if segment_index < 0 or segment_count < 1 or segment_index >= segment_count:
        raise SnapshotValidationError("Invalid snapshot segment metadata")
    if store.snapshot_exists(snapshot_id):
        return {"status": "duplicate", "snapshot_id": snapshot_id, "complete": True}

    repository = snapshot["repository"]
    repository_id = str(repository["repository_id"])
    registered = (repository_policy or {}).get(repository_id)
    if require_registered_repository and not isinstance(registered, dict):
        raise SnapshotValidationError(f"Repository is not registered: {repository_id}")
    if isinstance(registered, dict) and registered.get("enabled", True) is False:
        raise SnapshotValidationError(f"Repository is disabled: {repository_id}")
    trusted_classification = (
        str(registered.get("classification")) if isinstance(registered, dict) and registered.get("classification")
        else str(repository.get("classification", "CONFIDENTIAL"))
    )
    trusted_groups = (
        {str(value) for value in registered.get("allowed_groups", [])}
        if isinstance(registered, dict)
        else {str(value) for value in repository.get("allowed_groups", [])}
    )
    revision = str(repository["commit"])
    generated_at = datetime.fromisoformat(str(snapshot["generated_at"]).replace("Z", "+00:00"))
    document_by_resource: dict[str, str] = {}

    for chunk in snapshot["chunks"]:
        if not isinstance(chunk, dict):
            raise SnapshotValidationError("Every chunk must be an object")
        classification = _classification(trusted_classification)
        allowed_groups = trusted_groups
        resource_id = str(chunk.get("resource_id", ""))
        if not resource_id.startswith(f"repo:{repository_id}"):
            raise SnapshotValidationError(f"Chunk resource is outside repository namespace: {resource_id}")
        content = str(chunk.get("content", ""))
        if _contains_private_key_block(content):
            raise SnapshotValidationError(f"Unredacted private key block in {resource_id}")
        tags = {
            str(value) for value in chunk.get("tags", [])
        } | {
            f"repository:{repository_id}",
            f"path:{chunk.get('path', '')}",
            f"kind:{chunk.get('kind', 'unknown')}",
            f"language:{chunk.get('language', 'text')}",
        }
        document = store.upsert_document(
            DocumentIn(
                source="repository",
                resource_id=resource_id,
                title=str(chunk.get("title") or resource_id),
                content=content,
                classification=classification,
                allowed_groups=allowed_groups,
                tags=tags,
                revision=str(chunk.get("revision") or revision),
                authoritative=bool(chunk.get("authoritative", True)),
                updated_at=generated_at,
            ),
            snapshot_id=snapshot_id,
        )
        document_by_resource[resource_id] = document.id

    for resource_id in snapshot.get("deleted_resources", []):
        store.mark_resource_deleted("repository", str(resource_id), snapshot_id)

    memory_service = MemoryService(
        store, settings or Settings(database_path=store.path, audit_hmac_key="repository-ingestion")
    )
    memories_ingested = 0
    memory_failures = 0
    for candidate in snapshot.get("memory_candidates", []):
        if not isinstance(candidate, dict):
            memory_failures += 1
            continue
        try:
            memory_service.ingest_candidate(
                candidate,
                repository_id=repository_id,
                classification=_classification(trusted_classification),
                allowed_groups=trusted_groups,
                revision=revision,
                observed_at=generated_at,
            )
            memories_ingested += 1
        except (KeyError, TypeError, ValueError):
            memory_failures += 1
    memories_retired = 0
    for memory_key in snapshot.get("deleted_memory_keys", []):
        if store.set_memory_status(str(memory_key), MemoryStatus.RETIRED, generated_at):
            memories_retired += 1

    edges_added = 0
    unresolved_edges = 0
    for edge in snapshot.get("edges", []):
        if not isinstance(edge, dict):
            continue
        from_id = document_by_resource.get(str(edge.get("from_resource_id", "")))
        to_id = document_by_resource.get(str(edge.get("to_resource_id", "")))
        if not from_id:
            docs = store.find_by_resource_ids([str(edge.get("from_resource_id", ""))])
            from_id = docs[0].id if docs else None
        if not to_id:
            docs = store.find_by_resource_ids([str(edge.get("to_resource_id", ""))])
            to_id = docs[0].id if docs else None
        if not from_id or not to_id:
            unresolved_edges += 1
            continue
        store.add_edge(
            EdgeIn(
                from_id=from_id,
                relation=str(edge.get("relation", "RELATED_TO"))[:100],
                to_id=to_id,
                provenance=edge.get("provenance", "EXTRACTED"),
                confidence=edge.get("confidence", edge.get("legacy_confidence", "STATIC")),
                source_resource_id=str(edge.get("source_resource_id", ""))[:500],
                source_path=str(edge.get("source_path", ""))[:1000],
                source_line=edge.get("source_line"),
                rationale=str(edge.get("rationale", ""))[:2000],
            )
        )
        edges_added += 1

    refs = snapshot.get("source_references", {})
    default_classification = _classification(trusted_classification)
    groups = trusted_groups
    if queue_remote_enrichment:
        for key in refs.get("jira_keys", []):
            store.queue_enrichment("jira", str(key), repository_id, groups, default_classification)
        for page_id in refs.get("confluence_page_ids", []):
            store.queue_enrichment(
                "confluence", str(page_id), repository_id, groups, default_classification
            )
        for incident_id in refs.get("servicenow_incident_ids", []):
            store.queue_enrichment(
                "servicenow", str(incident_id), repository_id, groups, default_classification
            )

    new_segment = store.register_snapshot_segment(
        snapshot_id, segment_index, segment_count, bundle_hash
    )
    if not new_segment:
        return {
            "status": "duplicate_segment",
            "snapshot_id": snapshot_id,
            "segment_index": segment_index,
        }
    received, expected, combined_hash = store.snapshot_segment_progress(snapshot_id)
    complete = received == expected == segment_count
    if complete:
        store.register_snapshot(
            snapshot_id=snapshot_id,
            repository_id=repository_id,
            revision=revision,
            generated_at=str(snapshot["generated_at"]),
            bundle_hash=combined_hash,
            source_references=refs,
            statistics=snapshot.get("scan_statistics", {}),
        )
    return {
        "status": "accepted",
        "snapshot_id": snapshot_id,
        "repository_id": repository_id,
        "revision": revision,
        "segment_index": segment_index,
        "segments_received": received,
        "segment_count": segment_count,
        "complete": complete,
        "documents_ingested": len(document_by_resource),
        "edges_added": edges_added,
        "unresolved_edges": unresolved_edges,
        "deleted_resources": len(snapshot.get("deleted_resources", [])),
        "memories_ingested": memories_ingested,
        "memory_failures": memory_failures,
        "memories_retired": memories_retired,
        "bundle_hash": bundle_hash,
    }


def _contains_private_key_block(content: str) -> bool:
    """Detect an actual PEM block without rejecting scanner source-code patterns."""
    return re.search(
        r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
        r"\s+[A-Za-z0-9+/=\r\n]{64,}"
        r"-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
        content,
        re.MULTILINE,
    ) is not None
