from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from engineering_intelligence.domain.models import Classification


class OKFTrustTier(StrEnum):
    UNVERIFIED = "unverified"
    MACHINE_CONFIRMED = "machine-confirmed"
    HUMAN_REVIEWED = "human-reviewed"


class OKFSource(BaseModel):
    resource: str
    id: str | None = None
    title: str | None = None
    author: str | None = None
    usage_count: int | None = Field(default=None, ge=0)
    last_modified: date | None = None
    usage_window: dict[str, date] | None = None


class OKFActorEvent(BaseModel):
    by: str
    at: datetime | None = None


class OKFParameter(BaseModel):
    name: str
    type: str
    required: bool = True


class OKFExecutor(BaseModel):
    resource: str
    receipt: list[str] = Field(default_factory=list)


class OKFAttester(BaseModel):
    resource: str


class OKFConcept(BaseModel):
    concept_id: str
    path: str
    type: str
    title: str
    description: str = ""
    resource: str | None = None
    tags: set[str] = Field(default_factory=set)
    sources: list[OKFSource] = Field(default_factory=list)
    usage_window: dict[str, date] | None = None
    generated: OKFActorEvent | None = None
    verified: list[OKFActorEvent] = Field(default_factory=list)
    status: Literal["draft", "stable", "deprecated"] = "stable"
    stale_after: date | None = None
    body: str = ""
    links: list[str] = Field(default_factory=list)
    extensions: dict[str, Any] = Field(default_factory=dict)
    runtime: str | None = None
    parameters: list[OKFParameter] = Field(default_factory=list)
    computation: str | None = None
    executor: OKFExecutor | None = None
    attester: OKFAttester | None = None

    @property
    def trust_tier(self) -> OKFTrustTier:
        if not self.verified:
            return OKFTrustTier.UNVERIFIED
        if any(event.by.startswith("human:") for event in self.verified):
            return OKFTrustTier.HUMAN_REVIEWED
        return OKFTrustTier.MACHINE_CONFIRMED

    def is_stale(self, today: date | None = None) -> bool:
        today = today or date.today()
        return self.stale_after is not None and today >= self.stale_after


class OKFBundlePayload(BaseModel):
    files: dict[str, str]


class OKFValidationIssue(BaseModel):
    severity: Literal["error", "warning"]
    path: str
    message: str


class OKFConceptSummary(BaseModel):
    concept_id: str
    type: str
    title: str
    trust_tier: OKFTrustTier
    status: str
    stale: bool
    source_count: int
    link_count: int
    attested_computation: bool = False


class OKFValidationReport(BaseModel):
    okf_version: str = "0.2"
    conformant: bool
    concept_count: int
    issues: list[OKFValidationIssue] = Field(default_factory=list)
    concepts: list[OKFConceptSummary] = Field(default_factory=list)


class OKFImportRequest(BaseModel):
    bundle: OKFBundlePayload
    repository_id: str = ""
    classification: Classification = Classification.INTERNAL
    allowed_groups: set[str] = Field(default_factory=set)
    create_memories: bool = True


class OKFImportResult(BaseModel):
    concept_count: int
    documents_upserted: int
    memories_upserted: int
    graph_links_added: int
    trust_tiers: dict[str, int] = Field(default_factory=dict)
    stale_concepts: int = 0
    warnings: list[str] = Field(default_factory=list)


class OKFExportRequest(BaseModel):
    query: str = ""
    repository: str | None = None
    limit: int = Field(default=100, ge=1, le=1000)
    include_contested: bool = True


class OKFExportResult(BaseModel):
    okf_version: str = "0.2"
    concept_count: int
    bundle: OKFBundlePayload
