from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import (
    Classification,
    MemoryConsolidationRequest,
    MemoryConsolidationResult,
    MemoryEvidence,
    MemoryObject,
    MemoryObjectIn,
    MemoryObservation,
    MemoryObservationIn,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.memory.dates import normalize_relative_dates
from engineering_intelligence.persistence.interfaces import MemoryRepository
from engineering_intelligence.security.redaction import Redactor


class MemoryConfidenceEngine:
    """Deterministic confidence calculation with an explainable score."""

    SOURCE_WEIGHTS = {
        "code": 0.98,
        "runtime_trace": 0.98,
        "incident_rca": 0.96,
        "architecture_decision": 0.95,
        "approved_standard": 0.94,
        "interface_contract": 0.93,
        "confluence": 0.86,
        "jira": 0.80,
        "pull_request_review": 0.76,
        "commit": 0.68,
        "slack": 0.48,
        "document": 0.60,
        "scanner": 0.70,
    }

    def calculate(self, evidence: list[MemoryEvidence], status: MemoryStatus) -> tuple[float, str]:
        if not evidence:
            base = 0.40 if status == MemoryStatus.DRAFT else 0.50
            return base, "No corroborating evidence has been registered"

        weighted = []
        sources: set[str] = set()
        evidence_types: set[str] = set()
        now = datetime.now(timezone.utc)
        for item in evidence:
            source_weight = self.SOURCE_WEIGHTS.get(item.evidence_type, item.authority)
            authority = max(0.0, min(1.0, (source_weight + item.authority) / 2))
            age_days = max(0.0, (now - item.observed_at).total_seconds() / 86400)
            recency = 0.85 + 0.15 / (1.0 + age_days / 730.0)
            relationship_factor = 0.55 if item.relationship == "contradicts" else 1.0
            weighted.append(authority * recency * relationship_factor)
            sources.add(item.source)
            evidence_types.add(item.evidence_type)

        strongest = max(weighted)
        mean = sum(weighted) / len(weighted)
        corroboration = min(0.12, max(0, len(sources) - 1) * 0.04)
        diversity = min(0.06, max(0, len(evidence_types) - 1) * 0.02)
        contradiction_count = sum(1 for item in evidence if item.relationship == "contradicts")
        contradiction_penalty = min(0.35, contradiction_count * 0.12)
        status_penalty = 0.15 if status == MemoryStatus.CONTESTED else 0.0
        score = min(0.99, strongest * 0.65 + mean * 0.35 + corroboration + diversity)
        score = max(0.05, score - contradiction_penalty - status_penalty)
        reason = (
            f"Calculated from {len(evidence)} evidence item(s), {len(sources)} source(s), "
            f"strongest authority {strongest:.2f}"
        )
        if contradiction_count:
            reason += f", with {contradiction_count} contradiction(s)"
        return round(score, 4), reason


class MemoryService:
    def __init__(self, store: MemoryRepository, settings: Settings):
        self.store = store
        self.settings = settings
        self.confidence = MemoryConfidenceEngine()
        self.redactor = Redactor()

    def observe(
        self, payload: MemoryObservationIn, principal: Principal | None = None
    ) -> MemoryObservation:
        payload.statement = normalize_relative_dates(payload.statement, payload.observed_at)
        payload.detail = normalize_relative_dates(payload.detail, payload.observed_at)
        statement, statement_findings = self.redactor.redact(payload.statement)
        detail, detail_findings = self.redactor.redact(payload.detail)
        payload.statement = statement
        payload.detail = detail
        observation = self.store.record_memory_observation(payload)
        self.store.append_audit(
            str(uuid4()),
            {
                "event": "engineering_memory_observation_recorded",
                "actor": principal.user_id if principal else "system",
                "subject_key": observation.subject_key,
                "source": observation.source,
                "resource_id": observation.resource_id,
                "relationship": observation.relationship,
                "redactions": len(statement_findings) + len(detail_findings),
                "content_hash": observation.content_hash,
            },
            self.settings.audit_hmac_key,
        )
        return observation

    def consolidate(
        self, request: MemoryConsolidationRequest, principal: Principal | None = None
    ) -> MemoryConsolidationResult:
        observations = self.store.memory_observations(request.subject_key, status="pending")
        if request.repository_ids:
            observations = [
                item for item in observations if item.repository_id in request.repository_ids
            ]
        if not observations:
            return MemoryConsolidationResult(
                subject_key=request.subject_key,
                observation_count=0,
                promoted=False,
                reason="No pending observations exist for this subject",
            )

        memory_key = request.memory_key or f"memory:{request.subject_key}"
        try:
            existing = self.store.get_memory(memory_key)
        except KeyError:
            existing = None

        new_evidence = [
            MemoryEvidence(
                source=item.source,
                resource_id=item.resource_id,
                revision=item.content_hash[:12],
                evidence_type=item.evidence_type,
                authority=item.authority,
                observed_at=item.observed_at,
                excerpt_hash=item.content_hash,
                relationship=item.relationship,
            )
            for item in observations
        ]
        evidence = _deduplicate_evidence(
            [*(existing.evidence if existing else []), *new_evidence]
        )
        has_contradiction = any(item.relationship == "contradicts" for item in observations)
        has_supersession = any(item.relationship == "supersedes" for item in observations)
        status = MemoryStatus.CONTESTED if has_contradiction and not has_supersession else MemoryStatus.ACTIVE
        confidence, reason = self.confidence.calculate(evidence, status)
        distinct_sources = {item.source for item in observations}
        strongest = max(item.authority for item in observations)
        qualifies = (
            request.force
            or (has_supersession and strongest >= 0.85)
            or strongest >= 0.90
            or (len(distinct_sources) >= 2 and confidence >= 0.70)
        )
        if not qualifies:
            return MemoryConsolidationResult(
                subject_key=request.subject_key,
                observation_count=len(observations),
                promoted=False,
                reason=(
                    f"Insufficient corroboration: {len(distinct_sources)} source(s), "
                    f"strongest authority {strongest:.2f}, confidence {confidence:.2f}"
                ),
            )

        classifications = [item.classification for item in observations]
        if existing:
            classifications.append(existing.classification)
        classification = max(classifications, key=lambda value: value.rank)

        constrained_group_sets = [item.allowed_groups for item in observations if item.allowed_groups]
        if existing and existing.allowed_groups:
            constrained_group_sets.append(existing.allowed_groups)
        if constrained_group_sets:
            allowed_groups = set.intersection(*constrained_group_sets)
            if not allowed_groups:
                allowed_groups = {"__memory_acl_quarantine__"}
                status = MemoryStatus.DRAFT
                reason += "; source ACLs have no common group, so the memory is quarantined"
        else:
            allowed_groups = set()

        repository_ids = {item.repository_id for item in observations if item.repository_id}
        resource_ids = {item.resource_id for item in observations}
        source_refs = {
            f"{item.source}:{item.resource_id}@{item.content_hash[:12]}" for item in observations
        }
        if existing:
            repository_ids.update(existing.repository_ids)
            resource_ids.update(existing.resource_ids)
            source_refs.update(existing.source_refs)

        ranked = sorted(
            observations,
            key=lambda item: (
                item.relationship == "supersedes",
                item.relationship == "supports",
                item.authority,
                item.observed_at,
            ),
            reverse=True,
        )
        preferred = next(
            (item for item in ranked if item.relationship in {"supports", "supersedes"}),
            ranked[0],
        )
        summary = preferred.statement
        detail_parts = []
        if existing and existing.summary != summary:
            detail_parts.append(f"Previous consolidated position: {existing.summary}")
        for item in ranked:
            label = {
                "supports": "Supporting evidence",
                "contradicts": "Contradicting evidence",
                "supersedes": "Superseding evidence",
            }[item.relationship]
            detail_parts.append(
                f"{label} [{item.observed_at.date().isoformat()}] "
                f"{item.source}:{item.resource_id}: {item.statement}"
            )
            if item.detail:
                detail_parts.append(f"Detail: {item.detail}")

        title = request.title or (existing.title if existing else "")
        if not title:
            title = request.subject_key.replace(":", " ").replace("-", " ").title()
        revision_material = "".join(
            sorted(
                f"{item.source}:{item.resource_id}:{item.revision}:{item.excerpt_hash}:"
                f"{item.relationship}"
                for item in evidence
            )
        )
        memory = self.create(
            MemoryObjectIn(
                memory_key=memory_key,
                memory_type=existing.memory_type if existing else observations[0].memory_type,
                title=title,
                summary=summary,
                detail="\n".join(detail_parts),
                owner=request.owner or (existing.owner if existing else ""),
                repository_ids=repository_ids,
                resource_ids=resource_ids,
                business_capabilities=(existing.business_capabilities if existing else set()),
                source_refs=source_refs,
                evidence=evidence,
                tags={
                    *(existing.tags if existing else set()),
                    "consolidated",
                    observations[0].memory_type.value,
                },
                classification=classification,
                allowed_groups=allowed_groups,
                confidence=confidence,
                confidence_reason=reason,
                status=status,
                valid_from=(
                    min(existing.valid_from, *(item.observed_at for item in observations))
                    if existing
                    else min(item.observed_at for item in observations)
                ),
                revision=hashlib.sha256(revision_material.encode()).hexdigest()[:16],
                supersedes=(existing.supersedes if existing else set()),
                updated_at=max(item.observed_at for item in observations),
            ),
            principal,
        )
        self.store.mark_observations_promoted(item.id for item in observations)
        return MemoryConsolidationResult(
            subject_key=request.subject_key,
            observation_count=len(observations),
            promoted=True,
            reason=reason,
            memory=memory,
        )

    def create(self, payload: MemoryObjectIn, principal: Principal | None = None) -> MemoryObject:
        summary, summary_findings = self.redactor.redact(payload.summary)
        detail, detail_findings = self.redactor.redact(payload.detail)
        payload.summary = summary
        payload.detail = detail
        if payload.confidence is None:
            payload.confidence, payload.confidence_reason = self.confidence.calculate(
                payload.evidence, payload.status
            )
        if summary_findings or detail_findings:
            payload.tags.add("redacted")
        memory = self.store.upsert_memory(payload)
        request_id = str(uuid4())
        self.store.append_audit(
            request_id,
            {
                "event": "engineering_memory_written",
                "actor": principal.user_id if principal else "system",
                "memory_key": memory.memory_key,
                "memory_type": memory.memory_type.value,
                "revision": memory.revision,
                "confidence": memory.confidence,
                "status": memory.status.value,
                "source_refs": sorted(memory.source_refs),
                "content_hash": memory.content_hash,
            },
            self.settings.audit_hmac_key,
        )
        return memory

    def ingest_candidate(
        self,
        candidate: dict,
        *,
        repository_id: str,
        classification: Classification,
        allowed_groups: set[str],
        revision: str,
        observed_at: datetime,
    ) -> MemoryObject:
        memory_type = MemoryType(str(candidate["memory_type"]))
        source_refs = {str(value) for value in candidate.get("source_refs", [])}
        evidence = [
            MemoryEvidence(
                source="repository",
                resource_id=str(candidate.get("resource_id", f"repo:{repository_id}")),
                revision=revision,
                evidence_type=str(candidate.get("evidence_type", "scanner")),
                authority=float(candidate.get("authority", 0.7)),
                observed_at=observed_at,
                excerpt_hash=str(candidate.get("content_hash", "")),
            )
        ]
        return self.create(
            MemoryObjectIn(
                memory_key=str(candidate["memory_key"]),
                memory_type=memory_type,
                title=str(candidate.get("title", candidate["memory_key"])),
                summary=str(candidate.get("summary", "")),
                detail=str(candidate.get("detail", "")),
                owner=str(candidate.get("owner", "")),
                repository_ids={repository_id},
                resource_ids={str(candidate.get("resource_id", f"repo:{repository_id}"))},
                business_capabilities={
                    str(value) for value in candidate.get("business_capabilities", [])
                },
                source_refs=source_refs,
                evidence=evidence,
                tags={str(value) for value in candidate.get("tags", [])},
                classification=classification,
                allowed_groups=allowed_groups,
                status=MemoryStatus(str(candidate.get("status", "active"))),
                valid_from=observed_at,
                revision=str(candidate.get("revision") or revision),
                supersedes={str(value) for value in candidate.get("supersedes", [])},
                updated_at=observed_at,
            )
        )

    def create_from_document(
        self,
        *,
        source: str,
        resource_id: str,
        revision: str,
        title: str,
        content: str,
        classification: Classification,
        allowed_groups: set[str],
        repository_ids: set[str],
        updated_at: datetime,
    ) -> MemoryObject | None:
        lowered = f"{title} {resource_id}".lower()
        if "incident" in lowered or "postmortem" in lowered or "root cause" in content.lower():
            memory_type = MemoryType.INCIDENT_LESSON
            key_prefix = "incident"
            evidence_type = "incident_rca"
        elif "adr" in lowered or "architecture decision" in content.lower():
            memory_type = MemoryType.ARCHITECTURE_DECISION
            key_prefix = "decision"
            evidence_type = "architecture_decision"
        elif "standard" in lowered or "control" in lowered:
            memory_type = MemoryType.CONTROL
            key_prefix = "control"
            evidence_type = "approved_standard"
        else:
            return None
        digest = hashlib.sha256(f"{source}:{resource_id}".encode()).hexdigest()[:16]
        summary = _summarise_text(content)
        return self.create(
            MemoryObjectIn(
                memory_key=f"{key_prefix}:{source}:{digest}",
                memory_type=memory_type,
                title=title,
                summary=summary,
                detail=content[:12000],
                repository_ids=repository_ids,
                resource_ids={resource_id},
                source_refs={f"{source}:{resource_id}@{revision}"},
                evidence=[
                    MemoryEvidence(
                        source=source,
                        resource_id=resource_id,
                        revision=revision,
                        evidence_type=evidence_type,
                        authority=MemoryConfidenceEngine.SOURCE_WEIGHTS[evidence_type],
                        observed_at=updated_at,
                        excerpt_hash=hashlib.sha256(content.encode()).hexdigest(),
                    )
                ],
                tags={memory_type.value, source},
                classification=classification,
                allowed_groups=allowed_groups,
                revision=revision,
                updated_at=updated_at,
                valid_from=updated_at,
            )
        )




def _summarise_text(text: str, limit: int = 900) -> str:
    lines = [line.strip(" #\t") for line in text.splitlines() if line.strip()]
    selected: list[str] = []
    size = 0
    for line in lines:
        if size + len(line) + 1 > limit:
            break
        selected.append(line)
        size += len(line) + 1
    return " ".join(selected) or "No summary available"


def _deduplicate_evidence(evidence: list[MemoryEvidence]) -> list[MemoryEvidence]:
    unique: dict[tuple[str, str, str, str, str], MemoryEvidence] = {}
    for item in evidence:
        key = (
            item.source,
            item.resource_id,
            item.revision,
            item.excerpt_hash,
            item.relationship,
        )
        current = unique.get(key)
        if current is None or item.authority > current.authority:
            unique[key] = item
    return sorted(
        unique.values(),
        key=lambda item: (item.observed_at, item.authority, item.source),
    )

# Compatibility export retained for pre-1.0 imports.
