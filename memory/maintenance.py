from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import (
    MemoryConsolidationRequest,
    MemoryIndex,
    MemoryIndexEntry,
    MemoryIndexTopic,
    MemoryLinkIn,
    MemoryMaintenanceAction,
    MemoryMaintenanceReport,
    MemoryMaintenanceRequest,
    MemoryMaintenanceStatus,
    MemoryObject,
    MemoryObjectIn,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.memory.dates import normalize_relative_dates
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.persistence.interfaces import MemoryMaintenanceStore

_NORMALISE_RE = re.compile(r"[^a-z0-9]+")


class MemoryMaintenanceService:
    """Periodic consolidation for the engineering organisational memory.

    The cycle mirrors a human memory-maintenance process but remains deterministic:
    orient, gather signals, consolidate evidence, then prune and rebuild a lean index.
    It never physically deletes memory objects. Superseded and stale objects remain in
    their revision timeline for audit and historical reconstruction.
    """

    TYPE_PRIORITY = {
        MemoryType.CONTROL: 1.00,
        MemoryType.ARCHITECTURE_DECISION: 0.98,
        MemoryType.INCIDENT_LESSON: 0.93,
        MemoryType.INTERFACE_CONTRACT: 0.90,
        MemoryType.ENGINEERING_PATTERN: 0.84,
        MemoryType.OWNERSHIP: 0.80,
        MemoryType.BUSINESS_CAPABILITY: 0.76,
        MemoryType.REVIEW_LESSON: 0.68,
        MemoryType.REPOSITORY_PROFILE: 0.62,
        MemoryType.WORKFLOW: 0.48,
    }
    AGE_PROTECTED_TYPES = {
        MemoryType.CONTROL,
        MemoryType.ARCHITECTURE_DECISION,
        MemoryType.INTERFACE_CONTRACT,
        MemoryType.OWNERSHIP,
        MemoryType.BUSINESS_CAPABILITY,
    }

    def __init__(self, store: MemoryMaintenanceStore, settings: Settings):
        self.store = store
        self.settings = settings
        self.memory = MemoryService(store, settings)

    @staticmethod
    def scope_key(request: MemoryMaintenanceRequest) -> str:
        scope = {
            "repositories": sorted(request.repository_ids),
            "memory_types": sorted(item.value for item in request.memory_types),
        }
        if not scope["repositories"] and not scope["memory_types"]:
            return "global"
        digest = hashlib.sha256(
            json.dumps(scope, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:16]
        if len(request.repository_ids) == 1 and not request.memory_types:
            return f"repository:{next(iter(request.repository_ids))}"
        return f"scope:{digest}"

    def check_due(self, request: MemoryMaintenanceRequest) -> MemoryMaintenanceStatus:
        scope_key = self.scope_key(request)
        now = datetime.now(timezone.utc)
        since = now - timedelta(days=request.observation_window_days)
        stats = self.store.memory_observation_statistics(
            since=since,
            repository_ids=request.repository_ids,
        )
        latest = self.store.latest_memory_maintenance_run(scope_key, applied_only=True)
        reasons: list[str] = []
        last_applied_at = latest["completed_at"] if latest else None
        if request.force:
            reasons.append("forced")
        if latest is None:
            reasons.append("first_run")
        elif now - last_applied_at >= timedelta(
            hours=self.settings.memory_consolidation_interval_hours
        ):
            reasons.append("scheduled_interval_elapsed")
        if int(stats["pending_observations"]) >= self.settings.memory_consolidation_min_pending_observations:
            reasons.append("pending_observation_threshold")
        if int(stats["contradictory_observations"]) > 0:
            reasons.append("contradictory_evidence")
        if int(stats["superseding_observations"]) > 0:
            reasons.append("superseding_evidence")
        return MemoryMaintenanceStatus(
            scope_key=scope_key,
            due=bool(reasons),
            reasons=reasons,
            last_applied_at=last_applied_at,
            pending_observations=int(stats["pending_observations"]),
            pending_subjects=int(stats["pending_subjects"]),
            contradictory_observations=int(stats["contradictory_observations"]),
        )

    def run(
        self,
        request: MemoryMaintenanceRequest,
        principal: Principal | None = None,
    ) -> MemoryMaintenanceReport:
        started_at = datetime.now(timezone.utc)
        run_id = str(uuid4())
        scope_key = self.scope_key(request)
        actions: list[MemoryMaintenanceAction] = []
        warnings: list[str] = []

        memories_before = self._scoped_memories(request)
        orientation = self._orientation(memories_before, request)
        actions.append(
            MemoryMaintenanceAction(
                phase="orient",
                action="inventory",
                target=scope_key,
                reason=(
                    f"Mapped {orientation['memory_count']} current memories and "
                    f"{orientation['pending_observations']} pending observations"
                ),
            )
        )

        since = started_at - timedelta(days=request.observation_window_days)
        observations = self.store.pending_memory_observations(
            since=since,
            repository_ids=request.repository_ids,
        )
        by_subject: dict[str, list] = defaultdict(list)
        for observation in observations:
            by_subject[observation.subject_key].append(observation)
        signals = {
            "window_start": since.isoformat(),
            "subjects": len(by_subject),
            "observations": len(observations),
            "corrections_or_contradictions": sum(
                1 for item in observations if item.relationship == "contradicts"
            ),
            "superseding_signals": sum(
                1 for item in observations if item.relationship == "supersedes"
            ),
            "high_authority_signals": sum(1 for item in observations if item.authority >= 0.90),
        }
        actions.append(
            MemoryMaintenanceAction(
                phase="gather",
                action="targeted_signal_scan",
                target=scope_key,
                reason=(
                    f"Gathered {len(observations)} observation(s) across "
                    f"{len(by_subject)} subject(s) without rescanning all source content"
                ),
            )
        )

        for subject_key, subject_observations in sorted(by_subject.items()):
            sources = {item.source for item in subject_observations}
            strongest = max(item.authority for item in subject_observations)
            significant = (
                request.force
                or strongest >= 0.90
                or len(sources) >= 2
                or any(
                    item.relationship in {"contradicts", "supersedes"}
                    for item in subject_observations
                )
            )
            if not significant:
                actions.append(
                    MemoryMaintenanceAction(
                        phase="consolidate",
                        action="retain_observation",
                        target=subject_key,
                        reason="Signal remains pending until it is corroborated or approved",
                    )
                )
                continue
            if request.dry_run:
                actions.append(
                    MemoryMaintenanceAction(
                        phase="consolidate",
                        action="would_consolidate",
                        target=subject_key,
                        reason=(
                            f"Eligible from {len(sources)} source(s), strongest authority "
                            f"{strongest:.2f}"
                        ),
                    )
                )
                continue
            result = self.memory.consolidate(
                MemoryConsolidationRequest(
                    subject_key=subject_key,
                    force=request.force,
                    repository_ids=request.repository_ids,
                ),
                principal,
            )
            actions.append(
                MemoryMaintenanceAction(
                    phase="consolidate",
                    action="consolidated" if result.promoted else "retained_observation",
                    target=subject_key,
                    reason=result.reason,
                    after_status=result.memory.status if result.memory else None,
                )
            )

        memories = self._scoped_memories(request)
        self._normalise_existing_dates(memories, request, actions)
        if not request.dry_run:
            memories = self._scoped_memories(request)
        simulated_retired: set[str] = set()
        self._deduplicate(memories, request, actions, simulated_retired)
        self._retire_stale(memories, request, actions, simulated_retired, started_at)

        current_for_index = self._scoped_memories(request) if not request.dry_run else memories
        index = self._build_index(
            current_for_index,
            scope_key=scope_key,
            max_quick_reference=request.max_quick_reference,
            excluded_keys=simulated_retired,
        )
        actions.append(
            MemoryMaintenanceAction(
                phase="index",
                action="rebuilt_index" if not request.dry_run else "would_rebuild_index",
                target=scope_key,
                reason=(
                    f"Quick reference contains {len(index.quick_reference)} item(s) from "
                    f"{index.source_memory_count} scoped memories"
                ),
            )
        )
        if not request.dry_run:
            self.store.upsert_memory_index(
                scope_key=scope_key,
                index_id=index.index_id,
                generated_at=index.generated_at,
                content_hash=index.content_hash,
                index=index.model_dump(mode="json"),
            )

        completed_at = datetime.now(timezone.utc)
        report = MemoryMaintenanceReport(
            run_id=run_id,
            scope_key=scope_key,
            started_at=started_at,
            completed_at=completed_at,
            dry_run=request.dry_run,
            orientation=orientation,
            signals=signals,
            actions=actions,
            index=index,
            warnings=warnings,
        )
        if not request.dry_run:
            self.store.record_memory_maintenance_run(
                run_id=run_id,
                scope_key=scope_key,
                started_at=started_at,
                completed_at=completed_at,
                applied=True,
                report=report.model_dump(mode="json"),
            )
            self.store.append_audit(
                run_id,
                {
                    "event": "engineering_memory_maintenance_completed",
                    "actor": principal.user_id if principal else "system",
                    "scope_key": scope_key,
                    "dry_run": False,
                    "actions": len(actions),
                    "index_hash": index.content_hash,
                },
                self.settings.audit_hmac_key,
            )
        return report

    def get_index(
        self,
        request: MemoryMaintenanceRequest,
        principal: Principal,
    ) -> MemoryIndex | None:
        scope_key = self.scope_key(request)
        raw = self.store.get_memory_index(scope_key)
        if raw is None:
            return None
        index = MemoryIndex.model_validate(raw)
        permitted: list[MemoryIndexEntry] = []
        for entry in index.quick_reference:
            try:
                memory = self.store.get_memory(entry.memory_key)
            except KeyError:
                continue
            if self.store._is_memory_accessible(memory, principal):
                permitted.append(entry)
        accessible = [
            item
            for item in self._scoped_memories(request)
            if self.store._is_memory_accessible(item, principal)
        ]
        filtered = self._build_index(
            accessible,
            scope_key=scope_key,
            max_quick_reference=request.max_quick_reference,
        )
        filtered.quick_reference = permitted[: request.max_quick_reference]
        filtered.content_hash = self._index_hash(filtered)
        return filtered

    def _scoped_memories(self, request: MemoryMaintenanceRequest) -> list[MemoryObject]:
        memories = self.store.all_current_memories()
        if request.repository_ids:
            memories = [
                item
                for item in memories
                if item.repository_ids.intersection(request.repository_ids)
            ]
        if request.memory_types:
            memories = [item for item in memories if item.memory_type in request.memory_types]
        return memories

    def _orientation(
        self,
        memories: list[MemoryObject],
        request: MemoryMaintenanceRequest,
    ) -> dict[str, object]:
        by_status: dict[str, int] = defaultdict(int)
        by_type: dict[str, int] = defaultdict(int)
        for memory in memories:
            by_status[memory.status.value] += 1
            by_type[memory.memory_type.value] += 1
        stats = self.store.memory_observation_statistics(
            repository_ids=request.repository_ids,
        )
        return {
            "memory_count": len(memories),
            "by_status": dict(sorted(by_status.items())),
            "by_type": dict(sorted(by_type.items())),
            **stats,
        }

    def _normalise_existing_dates(
        self,
        memories: list[MemoryObject],
        request: MemoryMaintenanceRequest,
        actions: list[MemoryMaintenanceAction],
    ) -> None:
        for memory in memories:
            if memory.status not in {MemoryStatus.ACTIVE, MemoryStatus.CONTESTED}:
                continue
            summary = normalize_relative_dates(memory.summary, memory.updated_at)
            detail = normalize_relative_dates(memory.detail, memory.updated_at)
            if summary == memory.summary and detail == memory.detail:
                continue
            actions.append(
                MemoryMaintenanceAction(
                    phase="consolidate",
                    action=(
                        "would_normalise_dates"
                        if request.dry_run
                        else "normalised_dates"
                    ),
                    target=memory.memory_key,
                    reason="Converted relative dates to durable absolute dates",
                    before_status=memory.status,
                    after_status=memory.status,
                )
            )
            if request.dry_run:
                continue
            revision_material = (
                f"{memory.revision}:date-normalised:{summary}:{detail}"
            )
            self.memory.create(
                MemoryObjectIn(
                    memory_key=memory.memory_key,
                    memory_type=memory.memory_type,
                    title=memory.title,
                    summary=summary,
                    detail=detail,
                    owner=memory.owner,
                    repository_ids=memory.repository_ids,
                    resource_ids=memory.resource_ids,
                    business_capabilities=memory.business_capabilities,
                    source_refs=memory.source_refs,
                    evidence=memory.evidence,
                    tags={*memory.tags, "date-normalised"},
                    classification=memory.classification,
                    allowed_groups=memory.allowed_groups,
                    confidence=memory.confidence,
                    confidence_reason=memory.confidence_reason,
                    status=memory.status,
                    valid_from=memory.valid_from,
                    valid_to=memory.valid_to,
                    revision=hashlib.sha256(revision_material.encode()).hexdigest()[:16],
                    supersedes=memory.supersedes,
                    updated_at=memory.updated_at + timedelta(microseconds=1),
                )
            )

    def _deduplicate(
        self,
        memories: list[MemoryObject],
        request: MemoryMaintenanceRequest,
        actions: list[MemoryMaintenanceAction],
        simulated_retired: set[str],
    ) -> None:
        buckets: dict[tuple, list[MemoryObject]] = defaultdict(list)
        for memory in memories:
            if memory.status not in {MemoryStatus.ACTIVE, MemoryStatus.CONTESTED}:
                continue
            fingerprint = _fact_fingerprint(memory.summary)
            if not fingerprint:
                continue
            key = (
                memory.memory_type,
                memory.classification,
                tuple(sorted(memory.allowed_groups)),
                fingerprint,
            )
            buckets[key].append(memory)

        for candidates in buckets.values():
            if len(candidates) < 2:
                continue
            ordered = sorted(
                candidates,
                key=lambda item: (
                    item.confidence,
                    len(item.evidence),
                    item.updated_at,
                    item.memory_key,
                ),
                reverse=True,
            )
            canonical = ordered[0]
            for duplicate in ordered[1:]:
                if not _same_scope(canonical, duplicate):
                    continue
                actions.append(
                    MemoryMaintenanceAction(
                        phase="prune",
                        action="would_retire_duplicate" if request.dry_run else "retired_duplicate",
                        target=duplicate.memory_key,
                        reason=f"Duplicate of higher-confidence memory {canonical.memory_key}",
                        before_status=duplicate.status,
                        after_status=MemoryStatus.RETIRED,
                    )
                )
                simulated_retired.add(duplicate.memory_key)
                if not request.dry_run:
                    self.store.set_memory_status(duplicate.memory_key, MemoryStatus.RETIRED)
                    self.store.add_memory_link(
                        MemoryLinkIn(
                            from_memory_key=duplicate.memory_key,
                            relation="duplicate_of",
                            to_memory_key=canonical.memory_key,
                            confidence=0.99,
                        )
                    )

    def _retire_stale(
        self,
        memories: list[MemoryObject],
        request: MemoryMaintenanceRequest,
        actions: list[MemoryMaintenanceAction],
        simulated_retired: set[str],
        now: datetime,
    ) -> None:
        for memory in memories:
            if memory.memory_key in simulated_retired:
                continue
            if memory.status != MemoryStatus.ACTIVE:
                continue
            reason = self._stale_reason(memory, request.stale_after_days, now)
            if not reason:
                continue
            actions.append(
                MemoryMaintenanceAction(
                    phase="prune",
                    action="would_retire_stale" if request.dry_run else "retired_stale",
                    target=memory.memory_key,
                    reason=reason,
                    before_status=memory.status,
                    after_status=MemoryStatus.RETIRED,
                )
            )
            simulated_retired.add(memory.memory_key)
            if not request.dry_run:
                self.store.set_memory_status(memory.memory_key, MemoryStatus.RETIRED, now)

    def _stale_reason(
        self,
        memory: MemoryObject,
        stale_after_days: int,
        now: datetime,
    ) -> str | None:
        if memory.valid_to and memory.valid_to <= now:
            return f"Validity ended on {memory.valid_to.date().isoformat()}"
        age_days = max(0.0, (now - memory.updated_at).total_seconds() / 86400)
        inactive = self.store.inactive_resource_ids(memory.resource_ids)
        if memory.resource_ids and inactive == memory.resource_ids and age_days > 30:
            if memory.confidence < 0.95:
                return "All linked repository resources are inactive or deleted"
        if memory.memory_type == MemoryType.WORKFLOW and age_days > min(stale_after_days, 45):
            return f"Workflow memory has had no update for {int(age_days)} days"
        if (
            memory.memory_type == MemoryType.REVIEW_LESSON
            and age_days > stale_after_days
            and memory.confidence < 0.75
        ):
            return "Old low-confidence review lesson has not been corroborated"
        if (
            memory.memory_type not in self.AGE_PROTECTED_TYPES
            and age_days > stale_after_days * 2
            and memory.confidence < 0.60
        ):
            return "Old low-confidence memory has no recent confirming evidence"
        return None

    def _build_index(
        self,
        memories: list[MemoryObject],
        *,
        scope_key: str,
        max_quick_reference: int,
        excluded_keys: set[str] | None = None,
    ) -> MemoryIndex:
        excluded = excluded_keys or set()
        topics: dict[MemoryType, MemoryIndexTopic] = {
            memory_type: MemoryIndexTopic(memory_type=memory_type)
            for memory_type in MemoryType
        }
        eligible: list[MemoryObject] = []
        for memory in memories:
            if memory.memory_key in excluded:
                status = MemoryStatus.RETIRED
            else:
                status = memory.status
            topic = topics[memory.memory_type]
            if status == MemoryStatus.ACTIVE:
                topic.active_count += 1
                eligible.append(memory)
            elif status == MemoryStatus.CONTESTED:
                topic.contested_count += 1
                eligible.append(memory)
            elif status == MemoryStatus.RETIRED:
                topic.retired_count += 1
            if topic.latest_update is None or memory.updated_at > topic.latest_update:
                topic.latest_update = memory.updated_at

        ranked = sorted(
            eligible,
            key=self._salience,
            reverse=True,
        )
        quick_reference = [
            MemoryIndexEntry(
                memory_key=memory.memory_key,
                memory_type=memory.memory_type,
                title=memory.title,
                summary=_compact(memory.summary, 320),
                confidence=memory.confidence,
                status=memory.status,
                updated_at=memory.updated_at,
            )
            for memory in ranked[:max_quick_reference]
        ]
        generated_at = datetime.now(timezone.utc)
        index = MemoryIndex(
            index_id=str(uuid4()),
            scope_key=scope_key,
            generated_at=generated_at,
            source_memory_count=len(memories),
            quick_reference=quick_reference,
            topics=[
                topic
                for topic in topics.values()
                if topic.active_count or topic.contested_count or topic.retired_count
            ],
            content_hash="pending",
        )
        index.content_hash = self._index_hash(index)
        return index

    def _salience(self, memory: MemoryObject) -> float:
        now = datetime.now(timezone.utc)
        age_days = max(0.0, (now - memory.updated_at).total_seconds() / 86400)
        recency = 1.0 / (1.0 + age_days / 365.0)
        diversity = min(1.0, len({item.source for item in memory.evidence}) / 3.0)
        status_penalty = 0.12 if memory.status == MemoryStatus.CONTESTED else 0.0
        return (
            memory.confidence * 0.50
            + self.TYPE_PRIORITY[memory.memory_type] * 0.25
            + recency * 0.15
            + diversity * 0.10
            - status_penalty
        )

    @staticmethod
    def _index_hash(index: MemoryIndex) -> str:
        material = index.model_dump(mode="json", exclude={"content_hash", "index_id"})
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def _fact_fingerprint(text: str) -> str:
    normalised = _NORMALISE_RE.sub(" ", text.lower()).strip()
    return hashlib.sha256(normalised.encode()).hexdigest() if normalised else ""


def _same_scope(first: MemoryObject, second: MemoryObject) -> bool:
    if first.repository_ids or second.repository_ids:
        return bool(first.repository_ids.intersection(second.repository_ids))
    return True


def _compact(text: str, limit: int) -> str:
    normalised = " ".join(text.split())
    if len(normalised) <= limit:
        return normalised
    return normalised[: limit - 1].rstrip() + "…"
