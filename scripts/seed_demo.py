import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import get_store
from engineering_intelligence.domain.models import (
    Classification,
    DocumentIn,
    EdgeIn,
    MemoryEvidence,
    MemoryObjectIn,
    MemoryType,
)
from engineering_intelligence.memory.service import MemoryService


def main() -> None:
    store = get_store()
    settings = get_settings()
    group = {"payments-engineering"}
    now = datetime.now(timezone.utc)
    ticket = store.upsert_document(
        DocumentIn(
            source="jira",
            resource_id="PAY-123",
            title="PAY-123 Add idempotency to authorisation requests",
            content=(
                "As a payments platform owner, I need duplicate authorisation requests to return "
                "the original decision. Acceptance criteria: use requestId as the idempotency key; "
                "retain decisions for 24 hours; do not log PAN values."
            ),
            classification=Classification.CONFIDENTIAL,
            allowed_groups=group,
            tags={"jira", "payments", "idempotency"},
            revision="7",
        )
    )
    code = store.upsert_document(
        DocumentIn(
            source="gitlab",
            resource_id="payments/authorisation-service:src/authorise.py",
            title="Authorisation service implementation",
            content=(
                "def authorise(request, repository):\n"
                "    existing = repository.find_by_request_id(request.request_id)\n"
                "    if existing:\n"
                "        return existing.decision\n"
                "    decision = assess(request)\n"
                "    repository.save(request.request_id, decision, ttl_hours=24)\n"
                "    return decision\n"
            ),
            classification=Classification.CONFIDENTIAL,
            allowed_groups=group,
            tags={"gitlab", "python", "authorisation"},
            revision="demo-sha-1",
        )
    )
    standard = store.upsert_document(
        DocumentIn(
            source="confluence",
            resource_id="ADR-042",
            title="ADR-042 Idempotent payment APIs",
            content=(
                "All payment mutation APIs must accept a stable request identifier. Duplicate "
                "requests must return the original result. Logs must contain only tokenised payment references."
            ),
            classification=Classification.INTERNAL,
            allowed_groups=group,
            tags={"adr", "payments", "api-standard"},
            revision="12",
        )
    )
    incident = store.upsert_document(
        DocumentIn(
            source="servicenow",
            resource_id="INC0012345",
            title="Duplicate authorisation incident",
            content=(
                "A retry storm produced duplicate downstream authorisation calls because the service "
                "did not persist the first decision before responding. Corrective action: atomic write-before-response."
            ),
            classification=Classification.RESTRICTED,
            allowed_groups=group,
            tags={"incident", "payments", "duplicate"},
            revision="closed-3",
        )
    )
    store.add_edge(EdgeIn(from_id=ticket.id, relation="IMPLEMENTED_BY", to_id=code.id))
    store.add_edge(EdgeIn(from_id=standard.id, relation="CONSTRAINS", to_id=code.id))
    store.add_edge(EdgeIn(from_id=incident.id, relation="AFFECTED", to_id=code.id))

    memory = MemoryService(store, settings)
    decision = memory.create(
        MemoryObjectIn(
            memory_key="decision:payments:idempotency",
            memory_type=MemoryType.ARCHITECTURE_DECISION,
            title="Idempotent payment mutation APIs",
            summary=(
                "All payment mutations require a stable request identifier and duplicate requests "
                "must return the original result."
            ),
            detail="Do not log PAN values. Persist the first decision before responding.",
            owner="payments-platform",
            repository_ids={"payments/authorisation-service"},
            resource_ids={code.resource_id},
            business_capabilities={"card-payments"},
            source_refs={"confluence:ADR-042@12"},
            evidence=[
                MemoryEvidence(
                    source="confluence",
                    resource_id="ADR-042",
                    revision="12",
                    evidence_type="architecture_decision",
                    authority=0.95,
                    observed_at=now,
                )
            ],
            tags={"payments", "idempotency", "architecture"},
            classification=Classification.CONFIDENTIAL,
            allowed_groups=group,
            revision="12",
        )
    )
    lesson = memory.create(
        MemoryObjectIn(
            memory_key="incident:payments:duplicate-authorisation",
            memory_type=MemoryType.INCIDENT_LESSON,
            title="Duplicate authorisation retry lesson",
            summary=(
                "A synchronous retry created duplicate downstream authorisations. Persist the first "
                "decision atomically before replying."
            ),
            owner="payments-platform",
            repository_ids={"payments/authorisation-service"},
            resource_ids={code.resource_id},
            source_refs={"servicenow:INC0012345@closed-3"},
            evidence=[
                MemoryEvidence(
                    source="servicenow",
                    resource_id="INC0012345",
                    revision="closed-3",
                    evidence_type="incident_rca",
                    authority=0.98,
                    observed_at=now,
                )
            ],
            tags={"payments", "incident", "retry"},
            classification=Classification.RESTRICTED,
            allowed_groups=group,
            revision="closed-3",
        )
    )
    print("Seeded demo context and organisational memory")
    print(f"Ticket document ID: {ticket.id}")
    print(f"Code document ID: {code.id}")
    print(f"Decision memory: {decision.memory_key}")
    print(f"Incident memory: {lesson.memory_key}")


if __name__ == "__main__":
    main()
