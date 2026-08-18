from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator


class Classification(StrEnum):
    PUBLIC = "PUBLIC"
    INTERNAL = "INTERNAL"
    CONFIDENTIAL = "CONFIDENTIAL"
    RESTRICTED = "RESTRICTED"
    PROHIBITED = "PROHIBITED"

    @property
    def rank(self) -> int:
        return list(Classification).index(self)


class EdgeProvenance(StrEnum):
    EXTRACTED = "EXTRACTED"
    INFERRED = "INFERRED"
    AMBIGUOUS = "AMBIGUOUS"


class ContextProfile(StrEnum):
    GENERATION = "generation"
    VERIFICATION = "verification"


class MemoryType(StrEnum):
    REPOSITORY_PROFILE = "repository_profile"
    ARCHITECTURE_DECISION = "architecture_decision"
    INCIDENT_LESSON = "incident_lesson"
    ENGINEERING_PATTERN = "engineering_pattern"
    OWNERSHIP = "ownership"
    INTERFACE_CONTRACT = "interface_contract"
    BUSINESS_CAPABILITY = "business_capability"
    CONTROL = "control"
    REVIEW_LESSON = "review_lesson"
    WORKFLOW = "workflow"


class MemoryStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    CONTESTED = "contested"
    SUPERSEDED = "superseded"
    RETIRED = "retired"


class Principal(BaseModel):
    user_id: str
    groups: set[str] = Field(default_factory=set)
    scopes: set[str] = Field(default_factory=set)
    model_class: Literal["local", "enterprise", "external"] = "enterprise"
    correlation_id: str = Field(default_factory=lambda: str(uuid4()))


class DocumentIn(BaseModel):
    source: str
    resource_id: str
    title: str
    content: str
    classification: Classification = Classification.INTERNAL
    allowed_groups: set[str] = Field(default_factory=set)
    tags: set[str] = Field(default_factory=set)
    revision: str = "latest"
    authoritative: bool = True
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Document(DocumentIn):
    id: str
    content_hash: str
    created_at: datetime


class EdgeIn(BaseModel):
    from_id: str
    relation: str
    to_id: str
    provenance: EdgeProvenance = EdgeProvenance.EXTRACTED
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source_resource_id: str = ""
    source_path: str = ""
    source_line: int | None = Field(default=None, ge=1)
    rationale: str = ""

    @model_validator(mode="before")
    @classmethod
    def normalise_legacy_confidence(cls, value):
        if not isinstance(value, dict):
            return value
        payload = dict(value)
        legacy = payload.get("confidence")
        if isinstance(legacy, str):
            mapping = {
                "DECLARED": (EdgeProvenance.EXTRACTED, 1.0),
                "STATIC": (EdgeProvenance.EXTRACTED, 1.0),
                "OBSERVED": (EdgeProvenance.EXTRACTED, 0.98),
                "CURATED": (EdgeProvenance.EXTRACTED, 1.0),
                "INFERRED": (EdgeProvenance.INFERRED, 0.8),
                "AMBIGUOUS": (EdgeProvenance.AMBIGUOUS, 0.45),
            }
            provenance, score = mapping.get(legacy.upper(), (EdgeProvenance.AMBIGUOUS, 0.5))
            payload["provenance"] = payload.get("provenance", provenance)
            payload["confidence"] = score
        return payload


class MemoryEvidence(BaseModel):
    source: str
    resource_id: str
    revision: str = "latest"
    evidence_type: str = "document"
    authority: float = Field(default=0.6, ge=0.0, le=1.0)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    excerpt_hash: str = ""
    relationship: str = "supports"


class MemoryObservationIn(BaseModel):
    subject_key: str
    memory_type: MemoryType
    statement: str
    detail: str = ""
    source: str
    resource_id: str
    repository_id: str = ""
    author: str = ""
    authority: float = Field(default=0.6, ge=0.0, le=1.0)
    evidence_type: str = "document"
    relationship: Literal["supports", "contradicts", "supersedes"] = "supports"
    classification: Classification = Classification.INTERNAL
    allowed_groups: set[str] = Field(default_factory=set)
    observed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MemoryObservation(MemoryObservationIn):
    id: str
    status: Literal["pending", "promoted", "rejected"] = "pending"
    content_hash: str
    created_at: datetime


class MemoryConsolidationRequest(BaseModel):
    subject_key: str
    force: bool = False
    memory_key: str | None = None
    title: str | None = None
    owner: str = ""
    repository_ids: set[str] = Field(default_factory=set)


class MemoryConsolidationResult(BaseModel):
    subject_key: str
    observation_count: int
    promoted: bool
    reason: str
    memory: MemoryObject | None = None


class MemoryObjectIn(BaseModel):
    memory_key: str
    memory_type: MemoryType
    title: str
    summary: str
    detail: str = ""
    owner: str = ""
    repository_ids: set[str] = Field(default_factory=set)
    resource_ids: set[str] = Field(default_factory=set)
    business_capabilities: set[str] = Field(default_factory=set)
    source_refs: set[str] = Field(default_factory=set)
    evidence: list[MemoryEvidence] = Field(default_factory=list)
    tags: set[str] = Field(default_factory=set)
    classification: Classification = Classification.INTERNAL
    allowed_groups: set[str] = Field(default_factory=set)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_reason: str = ""
    status: MemoryStatus = MemoryStatus.ACTIVE
    valid_from: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    valid_to: datetime | None = None
    revision: str = "latest"
    supersedes: set[str] = Field(default_factory=set)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class MemoryObject(MemoryObjectIn):
    id: str
    content_hash: str
    created_at: datetime


class MemoryLinkIn(BaseModel):
    from_memory_key: str
    relation: str
    to_memory_key: str
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class MemorySearchRequest(BaseModel):
    query: str
    repository: str | None = None
    resource_ids: list[str] = Field(default_factory=list)
    memory_types: set[MemoryType] = Field(default_factory=set)
    statuses: set[MemoryStatus] = Field(default_factory=lambda: {MemoryStatus.ACTIVE, MemoryStatus.CONTESTED})
    limit: int = Field(default=25, ge=1, le=200)


class MemorySearchItem(BaseModel):
    memory: MemoryObject
    score: float
    retrieval_reason: list[str] = Field(default_factory=list)


class EngineeringBriefRequest(BaseModel):
    task: str
    repository: str | None = None
    ticket_id: str | None = None
    changed_resource_ids: list[str] = Field(default_factory=list)
    limit_per_section: int = Field(default=8, ge=1, le=25)


class EngineeringBriefSection(BaseModel):
    name: str
    description: str
    items: list[MemorySearchItem] = Field(default_factory=list)


class EngineeringBrief(BaseModel):
    request_id: str
    created_at: datetime
    principal_id: str
    task: str
    repository: str | None
    headline: str
    sections: list[EngineeringBriefSection]
    source_count: int
    memory_count: int
    warnings: list[str] = Field(default_factory=list)


class MemoryIndexEntry(BaseModel):
    memory_key: str
    memory_type: MemoryType
    title: str
    summary: str
    confidence: float
    status: MemoryStatus
    updated_at: datetime


class MemoryIndexTopic(BaseModel):
    memory_type: MemoryType
    active_count: int = 0
    contested_count: int = 0
    retired_count: int = 0
    latest_update: datetime | None = None


class MemoryIndex(BaseModel):
    index_id: str
    scope_key: str
    generated_at: datetime
    source_memory_count: int
    quick_reference: list[MemoryIndexEntry] = Field(default_factory=list)
    topics: list[MemoryIndexTopic] = Field(default_factory=list)
    content_hash: str


class MemoryMaintenanceRequest(BaseModel):
    repository_ids: set[str] = Field(default_factory=set)
    memory_types: set[MemoryType] = Field(default_factory=set)
    observation_window_days: int = Field(default=30, ge=1, le=3650)
    stale_after_days: int = Field(default=180, ge=7, le=3650)
    max_quick_reference: int = Field(default=10, ge=1, le=50)
    dry_run: bool = True
    force: bool = False


class MemoryMaintenanceAction(BaseModel):
    phase: Literal["orient", "gather", "consolidate", "prune", "index"]
    action: str
    target: str
    reason: str
    before_status: MemoryStatus | None = None
    after_status: MemoryStatus | None = None


class MemoryMaintenanceReport(BaseModel):
    run_id: str
    scope_key: str
    started_at: datetime
    completed_at: datetime
    dry_run: bool
    orientation: dict[str, Any] = Field(default_factory=dict)
    signals: dict[str, Any] = Field(default_factory=dict)
    actions: list[MemoryMaintenanceAction] = Field(default_factory=list)
    index: MemoryIndex | None = None
    warnings: list[str] = Field(default_factory=list)


class MemoryMaintenanceStatus(BaseModel):
    scope_key: str
    due: bool
    reasons: list[str] = Field(default_factory=list)
    last_applied_at: datetime | None = None
    pending_observations: int = 0
    pending_subjects: int = 0
    contradictory_observations: int = 0


class ContextRequest(BaseModel):
    task: str
    profile: ContextProfile
    repository: str | None = None
    ticket_id: str | None = None
    changed_resource_ids: list[str] = Field(default_factory=list)
    seed_document_ids: list[str] = Field(default_factory=list)
    max_tokens: int | None = None
    graph_depth: int | None = None
    purpose: str = "software_delivery"
    include_memories: bool = True
    memory_types: set[MemoryType] = Field(default_factory=set)
    max_memory_tokens: int | None = None


class RedactionFinding(BaseModel):
    category: str
    count: int


class ContextItem(BaseModel):
    document_id: str
    source: str
    resource_id: str
    title: str
    content: str
    score: float
    classification: Classification
    revision: str
    content_hash: str
    retrieval_reason: list[str]
    redactions: list[RedactionFinding] = Field(default_factory=list)
    estimated_tokens: int


class MemoryContextItem(BaseModel):
    memory_id: str
    memory_key: str
    memory_type: MemoryType
    title: str
    summary: str
    detail: str
    owner: str
    confidence: float
    confidence_reason: str
    status: MemoryStatus
    classification: Classification
    revision: str
    content_hash: str
    source_refs: list[str]
    retrieval_reason: list[str]
    redactions: list[RedactionFinding] = Field(default_factory=list)
    estimated_tokens: int


class ModelRoute(BaseModel):
    route: Literal["deterministic", "local", "enterprise", "frontier", "human"]
    reason: str
    external_allowed: bool


class ContextQualityScore(BaseModel):
    value: float = Field(ge=0.0, le=1.0)
    reason: str


class ContextQualityReport(BaseModel):
    overall_score: float = Field(ge=0.0, le=1.0)
    grade: Literal["excellent", "good", "limited", "insufficient"]
    freshness: ContextQualityScore
    authority: ContextQualityScore
    coverage: ContextQualityScore
    confidence: ContextQualityScore
    provenance: ContextQualityScore
    token_efficiency: ContextQualityScore
    permission_integrity: ContextQualityScore
    warnings: list[str] = Field(default_factory=list)


class ContextManifest(BaseModel):
    request_id: str
    created_at: datetime
    principal_id: str
    profile: ContextProfile
    purpose: str
    model_route: ModelRoute
    total_estimated_tokens: int
    omitted_items: int
    policy_version: str
    items: list[ContextItem]
    memory_items: list[MemoryContextItem] = Field(default_factory=list)
    context_hash: str
    quality: ContextQualityReport | None = None
    warnings: list[str] = Field(default_factory=list)


class GraphNodeSummary(BaseModel):
    document_id: str
    resource_id: str
    title: str
    source: str
    classification: Classification
    tags: list[str] = Field(default_factory=list)
    degree: int = 0
    centrality: float = 0.0
    community_id: int | None = None


class GraphEdgeView(BaseModel):
    from_resource_id: str
    relation: str
    to_resource_id: str
    provenance: EdgeProvenance
    confidence: float
    source_resource_id: str = ""
    source_path: str = ""
    source_line: int | None = None
    rationale: str = ""


class GraphPathRequest(BaseModel):
    from_resource_id: str
    to_resource_id: str
    max_hops: int = Field(default=8, ge=1, le=30)


class GraphPathResponse(BaseModel):
    found: bool
    nodes: list[GraphNodeSummary] = Field(default_factory=list)
    edges: list[GraphEdgeView] = Field(default_factory=list)
    total_hops: int = 0
    warnings: list[str] = Field(default_factory=list)


class GraphExplainRequest(BaseModel):
    resource_id: str
    max_neighbours: int = Field(default=20, ge=1, le=100)


class GraphExplainResponse(BaseModel):
    node: GraphNodeSummary
    neighbours: list[GraphNodeSummary] = Field(default_factory=list)
    edges: list[GraphEdgeView] = Field(default_factory=list)
    rationale: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class GraphReportRequest(BaseModel):
    repository: str | None = None
    max_communities: int = Field(default=20, ge=1, le=100)
    max_nodes_per_community: int = Field(default=8, ge=1, le=50)
    max_surprises: int = Field(default=20, ge=1, le=100)


class GraphCommunity(BaseModel):
    community_id: int
    size: int
    top_nodes: list[GraphNodeSummary]
    relation_counts: dict[str, int] = Field(default_factory=dict)


class GraphSurprise(BaseModel):
    edge: GraphEdgeView
    score: float
    reason: str


class GraphReport(BaseModel):
    generated_at: datetime
    principal_id: str
    repository: str | None = None
    node_count: int
    edge_count: int
    community_count: int
    extraction_mix: dict[str, int] = Field(default_factory=dict)
    god_nodes: list[GraphNodeSummary] = Field(default_factory=list)
    communities: list[GraphCommunity] = Field(default_factory=list)
    surprising_connections: list[GraphSurprise] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class GraphQueryRequest(BaseModel):
    query: str
    repository: str | None = None
    max_depth: int = Field(default=2, ge=0, le=8)
    max_nodes: int = Field(default=30, ge=1, le=200)
    token_budget: int = Field(default=2000, ge=100, le=20000)


class GraphQueryResponse(BaseModel):
    query: str
    seeds: list[GraphNodeSummary] = Field(default_factory=list)
    nodes: list[GraphNodeSummary] = Field(default_factory=list)
    edges: list[GraphEdgeView] = Field(default_factory=list)
    estimated_tokens: int = 0
    warnings: list[str] = Field(default_factory=list)


class CanonicalEvent(BaseModel):
    event_id: str
    event_type: str
    source: str
    resource_id: str
    resource_version: str = "unknown"
    actor_id: str = "unknown"
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    received_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    classification: Classification = Classification.INTERNAL
    correlation_id: str = Field(default_factory=lambda: str(uuid4()))
    payload: dict[str, Any]
