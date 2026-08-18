from datetime import datetime, timedelta, timezone

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import (
    Classification,
    MemoryMaintenanceRequest,
    MemoryObjectIn,
    MemoryObservationIn,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.memory.maintenance import MemoryMaintenanceService
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.persistence.sqlite.store import SQLiteStore


def _principal() -> Principal:
    return Principal(
        user_id="memory-platform",
        groups={"payments"},
        scopes={"memory:read", "memory:write", "memory:admin"},
    )


def _service(tmp_path):
    store = SQLiteStore(str(tmp_path / "memory-maintenance.db"))
    settings = Settings(
        database_path=store.path,
        audit_hmac_key="test-key",
        memory_consolidation_min_pending_observations=2,
    )
    return store, settings, MemoryService(store, settings), MemoryMaintenanceService(store, settings)


def test_observations_normalise_relative_dates_before_persistence(tmp_path):
    store, _, service, _ = _service(tmp_path)
    observed_at = datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc)
    observation = service.observe(
        MemoryObservationIn(
            subject_key="payments:retry-change",
            memory_type=MemoryType.REVIEW_LESSON,
            statement="Yesterday we stopped synchronous retries; last week they caused duplicates.",
            source="gitlab",
            resource_id="payments/api!12#note-4",
            repository_id="payments/api",
            authority=0.8,
            observed_at=observed_at,
        ),
        _principal(),
    )
    assert "2026-07-19" in observation.statement
    assert "week commencing 2026-07-13" in observation.statement
    assert "yesterday" not in observation.statement.lower()
    assert store.memory_observations("payments:retry-change")[0].statement == observation.statement


def test_maintenance_consolidates_signals_and_builds_lean_index(tmp_path):
    store, settings, service, maintenance = _service(tmp_path)
    principal = _principal()
    service.observe(
        MemoryObservationIn(
            subject_key="payments:no-sync-retry",
            memory_type=MemoryType.REVIEW_LESSON,
            statement="Do not retry payment authorisation synchronously.",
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
    due = maintenance.check_due(
        MemoryMaintenanceRequest(repository_ids={"payments/api"}, dry_run=False)
    )
    assert due.due is True
    assert "first_run" in due.reasons

    report = maintenance.run(
        MemoryMaintenanceRequest(
            repository_ids={"payments/api"},
            max_quick_reference=3,
            dry_run=False,
        ),
        principal,
    )
    assert report.index is not None
    assert len(report.index.quick_reference) <= 3
    memory = store.get_memory("memory:payments:no-sync-retry")
    assert memory.status == MemoryStatus.ACTIVE
    assert memory.confidence >= 0.9
    assert store.get_memory_index(report.scope_key) is not None
    assert maintenance.check_due(
        MemoryMaintenanceRequest(repository_ids={"payments/api"}, dry_run=False)
    ).due is False


def test_dry_run_does_not_change_duplicate_memory_state(tmp_path):
    store, _, service, maintenance = _service(tmp_path)
    for key, confidence in (("pattern:one", 0.95), ("pattern:two", 0.70)):
        service.create(
            MemoryObjectIn(
                memory_key=key,
                memory_type=MemoryType.ENGINEERING_PATTERN,
                title=key,
                summary="All payment commands require an idempotency key.",
                repository_ids={"payments/api"},
                allowed_groups={"payments"},
                confidence=confidence,
                confidence_reason="test",
                revision="1",
            )
        )

    preview = maintenance.run(
        MemoryMaintenanceRequest(repository_ids={"payments/api"}, dry_run=True),
        _principal(),
    )
    assert any(action.action == "would_retire_duplicate" for action in preview.actions)
    assert store.get_memory("pattern:two").status == MemoryStatus.ACTIVE
    assert store.latest_memory_maintenance_run(preview.scope_key) is None

    maintenance.run(
        MemoryMaintenanceRequest(repository_ids={"payments/api"}, dry_run=False),
        _principal(),
    )
    assert store.get_memory("pattern:two").status == MemoryStatus.RETIRED


def test_stale_workflow_is_retired_but_architecture_memory_is_preserved(tmp_path):
    store, _, service, maintenance = _service(tmp_path)
    old = datetime.now(timezone.utc) - timedelta(days=90)
    service.create(
        MemoryObjectIn(
            memory_key="workflow:old-release",
            memory_type=MemoryType.WORKFLOW,
            title="Old release workflow",
            summary="Temporary workflow for the completed migration.",
            repository_ids={"payments/api"},
            confidence=0.7,
            confidence_reason="temporary",
            revision="1",
            updated_at=old,
            valid_from=old,
        )
    )
    service.create(
        MemoryObjectIn(
            memory_key="decision:old-but-valid",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Long-lived architecture decision",
            summary="Payment writes remain idempotent.",
            repository_ids={"payments/api"},
            confidence=0.55,
            confidence_reason="historic",
            revision="1",
            updated_at=old - timedelta(days=400),
            valid_from=old - timedelta(days=400),
        )
    )

    maintenance.run(
        MemoryMaintenanceRequest(
            repository_ids={"payments/api"},
            stale_after_days=30,
            dry_run=False,
        ),
        _principal(),
    )
    assert store.get_memory("workflow:old-release").status == MemoryStatus.RETIRED
    assert store.get_memory("decision:old-but-valid").status == MemoryStatus.ACTIVE


def test_same_memory_key_new_revision_marks_previous_revision_superseded(tmp_path):
    store, _, service, _ = _service(tmp_path)
    principal = _principal()
    service.create(
        MemoryObjectIn(
            memory_key="decision:payments:retry",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Retry strategy",
            summary="Use synchronous retries.",
            allowed_groups={"payments"},
            revision="1",
        )
    )
    service.create(
        MemoryObjectIn(
            memory_key="decision:payments:retry",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Retry strategy",
            summary="Use asynchronous retries.",
            allowed_groups={"payments"},
            revision="2",
        )
    )
    timeline = store.memory_timeline("decision:payments:retry", principal)
    assert timeline[0].revision == "2"
    assert timeline[0].status == MemoryStatus.ACTIVE
    assert timeline[1].revision == "1"
    assert timeline[1].status == MemoryStatus.SUPERSEDED


def test_maintenance_normalises_dates_in_existing_memory_without_losing_history(tmp_path):
    store, _, service, maintenance = _service(tmp_path)
    updated_at = datetime(2026, 7, 20, 8, 0, tzinfo=timezone.utc)
    service.create(
        MemoryObjectIn(
            memory_key="incident:relative-date",
            memory_type=MemoryType.INCIDENT_LESSON,
            title="Relative date incident",
            summary="Yesterday a retry storm caused duplicate calls.",
            repository_ids={"payments/api"},
            allowed_groups={"payments"},
            confidence=0.96,
            confidence_reason="RCA",
            revision="1",
            updated_at=updated_at,
            valid_from=updated_at,
        )
    )
    maintenance.run(
        MemoryMaintenanceRequest(repository_ids={"payments/api"}, dry_run=False),
        _principal(),
    )
    current = store.get_memory("incident:relative-date")
    assert "2026-07-19" in current.summary
    timeline = store.memory_timeline("incident:relative-date", _principal())
    assert len(timeline) == 2
    assert timeline[1].status == MemoryStatus.SUPERSEDED


def test_low_authority_superseding_signal_does_not_override_memory(tmp_path):
    store, _, service, maintenance = _service(tmp_path)
    service.observe(
        MemoryObservationIn(
            subject_key="payments:retry-policy",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            statement="Replace asynchronous retries with synchronous retries.",
            source="slack",
            resource_id="channel:payments:message:1",
            repository_id="payments/api",
            authority=0.48,
            evidence_type="slack",
            relationship="supersedes",
            allowed_groups={"payments"},
        ),
        _principal(),
    )
    report = maintenance.run(
        MemoryMaintenanceRequest(repository_ids={"payments/api"}, dry_run=False),
        _principal(),
    )
    assert any(
        action.target == "payments:retry-policy"
        and action.action == "retained_observation"
        for action in report.actions
    )
    assert store.memory_observations("payments:retry-policy", status="pending")
