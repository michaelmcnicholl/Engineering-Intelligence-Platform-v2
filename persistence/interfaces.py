from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Protocol

from engineering_intelligence.domain.models import (
    Document,
    DocumentIn,
    EdgeIn,
    MemoryLinkIn,
    MemoryObject,
    MemoryObjectIn,
    MemoryObservation,
    MemoryObservationIn,
    MemoryStatus,
    MemoryType,
    Principal,
)


class DocumentRepository(Protocol):
    def upsert_document(self, payload: DocumentIn, snapshot_id: str = "") -> Document: ...
    def mark_resource_deleted(self, source: str, resource_id: str, snapshot_id: str) -> bool: ...
    def add_edge(self, edge: EdgeIn) -> None: ...
    def get_document(self, document_id: str) -> Document: ...
    def find_by_resource_ids(self, resource_ids: Iterable[str]) -> list[Document]: ...
    def search(self, query: str, principal: Principal, limit: int = 50) -> list[tuple[Document, float]]: ...
    def graph_expand(
        self, seed_ids: Iterable[str], principal: Principal, max_depth: int
    ) -> list[tuple[Document, int, str]]: ...
    def graph_snapshot(self, principal: Principal) -> tuple[list[Document], list[EdgeIn]]: ...


class MemoryRepository(Protocol):
    def record_memory_observation(self, payload: MemoryObservationIn) -> MemoryObservation: ...
    def get_memory_observation(self, observation_id: str) -> MemoryObservation: ...
    def memory_observations(self, subject_key: str, status: str | None = None) -> list[MemoryObservation]: ...
    def mark_observations_promoted(self, observation_ids: Iterable[str]) -> None: ...
    def upsert_memory(self, payload: MemoryObjectIn) -> MemoryObject: ...
    def set_memory_status(self, memory_key: str, status: MemoryStatus, when: datetime) -> bool: ...
    def add_memory_link(self, link: MemoryLinkIn) -> None: ...
    def get_memory(self, memory_key: str, revision: str | None = None) -> MemoryObject: ...
    def memory_timeline(self, memory_key: str) -> list[MemoryObject]: ...
    def search_memories(
        self,
        query: str,
        principal: Principal,
        *,
        repository: str | None = None,
        resource_ids: Iterable[str] = (),
        memory_types: set[MemoryType] | None = None,
        statuses: set[MemoryStatus] | None = None,
        limit: int = 25,
    ) -> list[tuple[MemoryObject, float, list[str]]]: ...
    def memory_graph_expand(
        self, seed_keys: Iterable[str], principal: Principal, max_depth: int
    ) -> list[tuple[MemoryObject, int, str]]: ...
    def memory_statistics(self, repository_ids: Iterable[str] = ()) -> dict[str, object]: ...
    def all_current_memories(self, repository_ids: Iterable[str] = ()) -> list[MemoryObject]: ...
    def pending_memory_observations(
        self, *, since: datetime | None = None, repository_ids: Iterable[str] = ()
    ) -> list[MemoryObservation]: ...
    def memory_observation_statistics(
        self, *, since: datetime | None = None, repository_ids: Iterable[str] = ()
    ) -> dict[str, object]: ...
    def inactive_resource_ids(self, resource_ids: Iterable[str]) -> set[str]: ...
    def record_memory_maintenance_run(
        self,
        *,
        run_id: str,
        scope_key: str,
        started_at: datetime,
        completed_at: datetime,
        applied: bool,
        report: dict,
    ) -> None: ...
    def latest_memory_maintenance_run(
        self, scope_key: str, *, applied_only: bool = True
    ) -> dict[str, object] | None: ...
    def upsert_memory_index(
        self,
        *,
        scope_key: str,
        index_id: str,
        generated_at: datetime,
        content_hash: str,
        index: dict,
    ) -> None: ...
    def get_memory_index(self, scope_key: str) -> dict[str, object] | None: ...


class OperationalRepository(Protocol):
    path: str

    def mark_event(self, event_id: str) -> bool: ...
    def register_snapshot_segment(
        self,
        snapshot_id: str,
        segment_index: int,
        segment_count: int,
        bundle_hash: str,
    ) -> bool: ...
    def snapshot_segment_progress(self, snapshot_id: str) -> tuple[int, int]: ...
    def register_snapshot(
        self,
        *,
        snapshot_id: str,
        repository_id: str,
        revision: str,
        generated_at: datetime,
        bundle_hash: str,
        source_references: dict,
        statistics: dict,
        status: str,
    ) -> None: ...
    def snapshot_exists(self, snapshot_id: str) -> bool: ...
    def queue_enrichment(
        self,
        source: str,
        resource_id: str,
        repository_id: str,
        allowed_groups: set[str],
        classification,
    ) -> None: ...
    def pending_enrichment(self, limit: int = 100) -> list[dict]: ...
    def complete_enrichment(self, source: str, resource_id: str, repository_id: str) -> None: ...
    def fail_enrichment(
        self, source: str, resource_id: str, repository_id: str, error: str
    ) -> None: ...


class AuditRepository(Protocol):
    def append_audit(self, request_id: str, record: dict, key: str) -> str: ...
    def audit_records(self, request_id: str) -> list[dict]: ...


class ContextStore(DocumentRepository, MemoryRepository, AuditRepository, Protocol):
    pass


class RepositoryIngestionStore(
    DocumentRepository, MemoryRepository, OperationalRepository, Protocol
):
    pass


class EnrichmentStore(DocumentRepository, MemoryRepository, OperationalRepository, Protocol):
    pass


class MemoryMaintenanceStore(MemoryRepository, Protocol):
    pass
