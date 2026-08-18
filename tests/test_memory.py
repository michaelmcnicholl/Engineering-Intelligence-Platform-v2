from datetime import datetime, timezone

from engineering_intelligence.config import Settings
from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.domain.models import (
    Classification,
    ContextProfile,
    ContextRequest,
    EngineeringBriefRequest,
    MemoryEvidence,
    MemoryObjectIn,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.persistence.sqlite.store import SQLiteStore


def _principal(groups: set[str]) -> Principal:
    return Principal(
        user_id="developer",
        groups=groups,
        scopes={"context:read", "memory:read", "memory:write"},
        model_class="enterprise",
    )


def test_engineering_memory_brief_is_permission_aware_and_confidence_scored(tmp_path):
    store = SQLiteStore(str(tmp_path / "memory.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="test-key")
    service = MemoryService(store, settings)
    observed = datetime.now(timezone.utc)

    decision = service.create(
        MemoryObjectIn(
            memory_key="decision:payments:retry",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Payment retry strategy",
            summary="Retries must be asynchronous and idempotent.",
            repository_ids={"payments/api"},
            resource_ids={"repo:payments/api:payment.py#authorise"},
            source_refs={"repository:ADR-17@abc"},
            evidence=[
                MemoryEvidence(
                    source="repository",
                    resource_id="ADR-17",
                    revision="abc",
                    evidence_type="architecture_decision",
                    authority=0.95,
                    observed_at=observed,
                )
            ],
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
            revision="abc",
        )
    )
    service.create(
        MemoryObjectIn(
            memory_key="incident:payments:duplicate",
            memory_type=MemoryType.INCIDENT_LESSON,
            title="Duplicate payment incident",
            summary="A synchronous retry created duplicate authorisations.",
            repository_ids={"payments/api"},
            source_refs={"servicenow:INC-342"},
            evidence=[
                MemoryEvidence(
                    source="servicenow",
                    resource_id="INC-342",
                    evidence_type="incident_rca",
                    authority=0.98,
                    observed_at=observed,
                )
            ],
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
            revision="1",
        )
    )
    service.create(
        MemoryObjectIn(
            memory_key="decision:mortgages:hidden",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Hidden mortgage decision",
            summary="Do not expose this to payments.",
            repository_ids={"mortgages/api"},
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"mortgages"},
            revision="1",
        )
    )

    principal = _principal({"payments"})
    brief = EngineeringBriefBuilder(store, settings).build(
        EngineeringBriefRequest(
            task="Change payment retries without duplicate authorisations",
            repository="payments/api",
            changed_resource_ids=["repo:payments/api:payment.py#authorise"],
        ),
        principal,
    )
    titles = [item.memory.title for section in brief.sections for item in section.items]
    assert "Payment retry strategy" in titles
    assert "Duplicate payment incident" in titles
    assert "Hidden mortgage decision" not in titles
    assert decision.confidence >= 0.9
    assert brief.source_count == 2


def test_context_manifest_includes_engineering_memory(tmp_path):
    store = SQLiteStore(str(tmp_path / "context-memory.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="test-key")
    MemoryService(store, settings).create(
        MemoryObjectIn(
            memory_key="pattern:payments:idempotency",
            memory_type=MemoryType.ENGINEERING_PATTERN,
            title="Payment idempotency pattern",
            summary="All payment commands require an idempotency key.",
            repository_ids={"payments/api"},
            resource_ids={"repo:payments/api:payment.py#authorise"},
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
            confidence=0.95,
            confidence_reason="Curated by the payments architecture owner",
            revision="1",
        )
    )
    manifest = ContextEngine(store, settings).build(
        ContextRequest(
            task="Implement idempotent payment authorisation",
            profile=ContextProfile.GENERATION,
            repository="payments/api",
            changed_resource_ids=["repo:payments/api:payment.py#authorise"],
        ),
        _principal({"payments"}),
    )
    assert [item.memory_key for item in manifest.memory_items] == [
        "pattern:payments:idempotency"
    ]
    assert manifest.total_estimated_tokens > 0


def test_memory_supersession_preserves_timeline(tmp_path):
    store = SQLiteStore(str(tmp_path / "timeline.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="test-key")
    service = MemoryService(store, settings)
    service.create(
        MemoryObjectIn(
            memory_key="decision:payments:sync",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Synchronous retry",
            summary="Use synchronous retry.",
            allowed_groups={"payments"},
            revision="1",
        )
    )
    service.create(
        MemoryObjectIn(
            memory_key="decision:payments:async",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Asynchronous retry",
            summary="Use asynchronous retry.",
            allowed_groups={"payments"},
            supersedes={"decision:payments:sync"},
            revision="1",
        )
    )
    principal = _principal({"payments"})
    old = store.get_memory("decision:payments:sync")
    assert old.status == MemoryStatus.SUPERSEDED
    assert store.memory_timeline("decision:payments:sync", principal)


def test_observations_require_corroboration_then_promote(tmp_path):
    from engineering_intelligence.domain.models import (
        MemoryConsolidationRequest,
        MemoryObservationIn,
    )

    store = SQLiteStore(str(tmp_path / "observations.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="test-key")
    service = MemoryService(store, settings)
    principal = _principal({"payments"})
    service.observe(
        MemoryObservationIn(
            subject_key="payments:no-sync-retry",
            memory_type=MemoryType.REVIEW_LESSON,
            statement="Do not retry payment authorisation synchronously.",
            source="gitlab",
            resource_id="payments/api!123#note-7",
            repository_id="payments/api",
            authority=0.76,
            evidence_type="pull_request_review",
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
        ),
        principal,
    )
    first = service.consolidate(
        MemoryConsolidationRequest(subject_key="payments:no-sync-retry"), principal
    )
    assert first.promoted is False
    service.observe(
        MemoryObservationIn(
            subject_key="payments:no-sync-retry",
            memory_type=MemoryType.REVIEW_LESSON,
            statement="A synchronous retry caused duplicate authorisations.",
            source="servicenow",
            resource_id="INC-342",
            repository_id="payments/api",
            authority=0.96,
            evidence_type="incident_rca",
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
        ),
        principal,
    )
    second = service.consolidate(
        MemoryConsolidationRequest(
            subject_key="payments:no-sync-retry",
            title="Avoid synchronous payment retries",
        ),
        principal,
    )
    assert second.promoted is True
    assert second.memory is not None
    assert second.memory.confidence >= 0.8
