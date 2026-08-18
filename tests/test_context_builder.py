from engineering_intelligence.config import Settings
from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.domain.models import (
    Classification,
    ContextProfile,
    ContextRequest,
    DocumentIn,
    EdgeIn,
    Principal,
)
from engineering_intelligence.persistence.sqlite.store import SQLiteStore


def test_generation_is_permission_filtered_and_redacted(tmp_path):
    store = SQLiteStore(str(tmp_path / "test.db"))
    ticket = store.upsert_document(
        DocumentIn(
            source="jira",
            resource_id="PAY-1",
            title="Payment ticket",
            content="Implement idempotency. owner@example.com",
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
            tags={"idempotency"},
        )
    )
    code = store.upsert_document(
        DocumentIn(
            source="gitlab",
            resource_id="repo:file.py",
            title="Payment code",
            content="def idempotent(): pass",
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"payments"},
            tags={"idempotency"},
        )
    )
    secret = store.upsert_document(
        DocumentIn(
            source="gitlab",
            resource_id="repo:secret.py",
            title="Other team",
            content="password=supersecret12345",
            classification=Classification.CONFIDENTIAL,
            allowed_groups={"other-team"},
            tags={"idempotency"},
        )
    )
    store.add_edge(EdgeIn(from_id=ticket.id, relation="IMPLEMENTED_BY", to_id=code.id))
    store.add_edge(EdgeIn(from_id=ticket.id, relation="UNRELATED", to_id=secret.id))

    principal = Principal(
        user_id="developer", groups={"payments"}, scopes={"context:read"}, model_class="enterprise"
    )
    manifest = ContextEngine(
        store, Settings(database_path=str(tmp_path / "test.db"), audit_hmac_key="test-key")
    ).build(
        ContextRequest(
            task="Implement idempotency",
            profile=ContextProfile.GENERATION,
            ticket_id="PAY-1",
            changed_resource_ids=["repo:file.py"],
        ),
        principal,
    )
    assert any(item.resource_id == "PAY-1" for item in manifest.items)
    assert any(item.resource_id == "repo:file.py" for item in manifest.items)
    assert all(item.resource_id != "repo:secret.py" for item in manifest.items)
    assert all("owner@example.com" not in item.content for item in manifest.items)
    assert store.audit_records(manifest.request_id)
