from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import PurePosixPath

import yaml

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import (
    DocumentIn,
    EdgeIn,
    EdgeProvenance,
    MemoryEvidence,
    MemoryObjectIn,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.okf.models import (
    OKFBundlePayload,
    OKFExportRequest,
    OKFExportResult,
    OKFImportRequest,
    OKFImportResult,
    OKFTrustTier,
    OKFValidationReport,
)
from engineering_intelligence.okf.parser import validate_bundle
from engineering_intelligence.persistence.interfaces import DocumentRepository, MemoryRepository


_TYPE_TO_MEMORY = {
    "architecture decision": MemoryType.ARCHITECTURE_DECISION,
    "adr": MemoryType.ARCHITECTURE_DECISION,
    "incident": MemoryType.INCIDENT_LESSON,
    "incident lesson": MemoryType.INCIDENT_LESSON,
    "engineering pattern": MemoryType.ENGINEERING_PATTERN,
    "ownership": MemoryType.OWNERSHIP,
    "api endpoint": MemoryType.INTERFACE_CONTRACT,
    "api contract": MemoryType.INTERFACE_CONTRACT,
    "interface contract": MemoryType.INTERFACE_CONTRACT,
    "business capability": MemoryType.BUSINESS_CAPABILITY,
    "control": MemoryType.CONTROL,
    "security control": MemoryType.CONTROL,
    "review lesson": MemoryType.REVIEW_LESSON,
    "workflow": MemoryType.WORKFLOW,
    "repository profile": MemoryType.REPOSITORY_PROFILE,
}


_MEMORY_EVIDENCE_TYPE = {
    MemoryType.ARCHITECTURE_DECISION: "architecture_decision",
    MemoryType.INCIDENT_LESSON: "incident_rca",
    MemoryType.INTERFACE_CONTRACT: "interface_contract",
    MemoryType.CONTROL: "approved_standard",
}

_MEMORY_TO_TYPE = {
    MemoryType.REPOSITORY_PROFILE: "Repository Profile",
    MemoryType.ARCHITECTURE_DECISION: "Architecture Decision",
    MemoryType.INCIDENT_LESSON: "Incident Lesson",
    MemoryType.ENGINEERING_PATTERN: "Engineering Pattern",
    MemoryType.OWNERSHIP: "Ownership",
    MemoryType.INTERFACE_CONTRACT: "Interface Contract",
    MemoryType.BUSINESS_CAPABILITY: "Business Capability",
    MemoryType.CONTROL: "Control",
    MemoryType.REVIEW_LESSON: "Review Lesson",
    MemoryType.WORKFLOW: "Workflow",
}


def _slug(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-.").lower()
    return value or "concept"


def _memory_status(status: str) -> MemoryStatus:
    return {
        "draft": MemoryStatus.DRAFT,
        "stable": MemoryStatus.ACTIVE,
        "deprecated": MemoryStatus.RETIRED,
    }[status]


def _okf_status(status: MemoryStatus) -> str:
    if status == MemoryStatus.DRAFT:
        return "draft"
    if status in {MemoryStatus.RETIRED, MemoryStatus.SUPERSEDED}:
        return "deprecated"
    return "stable"


def _trust_authority(tier: OKFTrustTier) -> float:
    return {
        OKFTrustTier.UNVERIFIED: 0.55,
        OKFTrustTier.MACHINE_CONFIRMED: 0.78,
        OKFTrustTier.HUMAN_REVIEWED: 0.94,
    }[tier]


class OKFService:
    """Produce and consume Open Knowledge Format v0.2 bundles.

    OKF is an interchange contract, not the platform's persistence model. Imported concepts
    remain ordinary permission-aware documents and, for recognised engineering types, memory
    objects. Unknown concept types are preserved as documents rather than rejected.
    """

    def __init__(self, store: DocumentRepository | MemoryRepository, settings: Settings):
        self.store = store
        self.settings = settings

    def validate(self, bundle: OKFBundlePayload) -> OKFValidationReport:
        report, _ = validate_bundle(bundle)
        return report

    def import_bundle(self, request: OKFImportRequest, principal: Principal) -> OKFImportResult:
        report, concepts = validate_bundle(request.bundle)
        errors = [item for item in report.issues if item.severity == "error"]
        if errors:
            raise ValueError("OKF bundle is not conformant: " + "; ".join(item.message for item in errors[:5]))

        memory_service = MemoryService(self.store, self.settings)
        documents = 0
        memories = 0
        links = 0
        stale = 0
        trust_tiers = {tier.value: 0 for tier in OKFTrustTier}
        resource_by_path: dict[str, str] = {}

        for concept in concepts:
            trust_tiers[concept.trust_tier.value] += 1
            stale += int(concept.is_stale())
            resource_id = concept.resource or f"okf:{concept.concept_id}"
            resource_by_path[concept.path] = resource_id
            updated_at = concept.generated.at if concept.generated and concept.generated.at else datetime.now(timezone.utc)
            metadata_lines = [
                f"OKF type: {concept.type}",
                f"Trust tier: {concept.trust_tier.value}",
                f"Lifecycle status: {concept.status}",
            ]
            if concept.stale_after:
                metadata_lines.append(f"Stale after: {concept.stale_after.isoformat()}")
            if concept.runtime:
                metadata_lines.append(f"Runtime: {concept.runtime}")
            if concept.executor:
                metadata_lines.append(f"Executor: {concept.executor.resource}")
            if concept.attester:
                metadata_lines.append(f"Attester: {concept.attester.resource}")
            document_content = "# OKF Metadata\n\n" + "\n".join(f"- {line}" for line in metadata_lines) + "\n\n" + concept.body
            okf_tags = {
                *concept.tags,
                f"okf:type:{concept.type}",
                f"okf:trust:{concept.trust_tier.value}",
                f"okf:status:{concept.status}",
            }
            if concept.is_stale():
                okf_tags.add("okf:stale")
            self.store.upsert_document(
                DocumentIn(
                    source="okf",
                    resource_id=resource_id,
                    title=concept.title,
                    content=document_content,
                    classification=request.classification,
                    allowed_groups=request.allowed_groups,
                    tags=okf_tags,
                    revision=updated_at.isoformat(),
                    authoritative=(
                        concept.trust_tier != OKFTrustTier.UNVERIFIED and not concept.is_stale()
                    ),
                    updated_at=updated_at,
                )
            )
            documents += 1

            memory_type = _TYPE_TO_MEMORY.get(concept.type.strip().lower())
            if request.create_memories and memory_type:
                evidence = [
                    MemoryEvidence(
                        source="okf",
                        resource_id=source.resource,
                        evidence_type=_MEMORY_EVIDENCE_TYPE.get(memory_type, "document"),
                        authority=(
                            _trust_authority(concept.trust_tier) * (0.65 if concept.is_stale() else 1.0)
                        ),
                        observed_at=updated_at,
                    )
                    for source in concept.sources
                ]
                if not evidence:
                    evidence = [MemoryEvidence(
                        source="okf",
                        resource_id=resource_id,
                        evidence_type=_MEMORY_EVIDENCE_TYPE.get(memory_type, "document"),
                        authority=(
                            _trust_authority(concept.trust_tier) * (0.65 if concept.is_stale() else 1.0)
                        ),
                        observed_at=updated_at,
                    )]
                detail = concept.body
                if concept.type == "Attested Computation":
                    detail += "\n\nAttested computation contract imported from OKF. Runtime execution remains consumer-side."
                memory_service.create(
                    MemoryObjectIn(
                        memory_key=f"okf:{concept.concept_id}",
                        memory_type=memory_type,
                        title=concept.title,
                        summary=concept.description or concept.title,
                        detail=detail,
                        repository_ids={request.repository_id} if request.repository_id else set(),
                        resource_ids={resource_id},
                        source_refs={source.resource for source in concept.sources},
                        evidence=evidence,
                        tags={*okf_tags, "okf"},
                        classification=request.classification,
                        allowed_groups=request.allowed_groups,
                        status=_memory_status(concept.status),
                        revision=(concept.generated.at.isoformat() if concept.generated and concept.generated.at else "latest"),
                        updated_at=updated_at,
                    ),
                    principal,
                )
                memories += 1

        for concept in concepts:
            from_id = resource_by_path.get(concept.path)
            if not from_id:
                continue
            for target in concept.links:
                to_id = resource_by_path.get(target)
                if not to_id:
                    continue
                self.store.add_edge(EdgeIn(
                    from_id=from_id,
                    relation="OKF_LINKS_TO",
                    to_id=to_id,
                    provenance=EdgeProvenance.EXTRACTED,
                    confidence=1.0,
                    source_resource_id=from_id,
                    source_path=concept.path,
                    rationale="Explicit markdown link in OKF concept",
                ))
                links += 1

        warnings = [f"{item.path}: {item.message}" for item in report.issues if item.severity == "warning"]
        return OKFImportResult(
            concept_count=len(concepts),
            documents_upserted=documents,
            memories_upserted=memories,
            graph_links_added=links,
            trust_tiers=trust_tiers,
            stale_concepts=stale,
            warnings=warnings,
        )

    def export_memories(self, request: OKFExportRequest, principal: Principal) -> OKFExportResult:
        statuses = {MemoryStatus.ACTIVE}
        if request.include_contested:
            statuses.add(MemoryStatus.CONTESTED)
        matches = self.store.search_memories(
            request.query,
            principal,
            repository=request.repository,
            statuses=statuses,
            limit=request.limit,
        )
        files: dict[str, str] = {}
        entries: list[tuple[str, str, str]] = []
        now = datetime.now(timezone.utc)
        for memory, _, _ in matches:
            path = f"memories/{memory.memory_type.value}/{_slug(memory.memory_key)}.md"
            sources = []
            for index, evidence in enumerate(memory.evidence, start=1):
                sources.append({
                    "id": f"evidence-{index}",
                    "resource": evidence.resource_id,
                    "title": f"{evidence.source} evidence",
                    "last_modified": evidence.observed_at.date().isoformat(),
                })
            metadata = {
                "type": _MEMORY_TO_TYPE[memory.memory_type],
                "title": memory.title,
                "description": memory.summary,
                "tags": sorted(memory.tags),
                "status": _okf_status(memory.status),
                "generated": {"by": "engineering-intelligence/1.2.0", "at": memory.updated_at.isoformat()},
                "sources": sources,
                "eip_memory_key": memory.memory_key,
            }
            if memory.resource_ids:
                metadata["resource"] = sorted(memory.resource_ids)[0]
            body = memory.detail or memory.summary
            files[path] = "---\n" + yaml.safe_dump(metadata, sort_keys=False).strip() + "\n---\n\n" + body.strip() + "\n"
            entries.append((path, memory.title, memory.summary))

        index_metadata = {"okf_version": "0.2"}
        lines = ["# Engineering Organisational Memory", ""]
        for path, title, description in entries:
            lines.append(f"* [{title}]({path}) - {description}")
        files["index.md"] = "---\n" + yaml.safe_dump(index_metadata, sort_keys=False).strip() + "\n---\n\n" + "\n".join(lines) + "\n"
        files["log.md"] = f"# Bundle Update Log\n\n## {now.date().isoformat()}\n* **Export**: Generated {len(entries)} concepts from the Engineering Intelligence Platform.\n"
        return OKFExportResult(
            concept_count=len(entries),
            bundle=OKFBundlePayload(files=files),
        )
