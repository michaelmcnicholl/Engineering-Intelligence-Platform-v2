from engineering_intelligence.config import Settings
from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.domain.models import (
    Classification,
    ContextProfile,
    ContextRequest,
    DocumentIn,
    Principal,
)
from engineering_intelligence.persistence.sqlite.store import SQLiteStore


def test_context_manifest_exposes_explainable_quality_score(tmp_path):
    store = SQLiteStore(str(tmp_path / "quality.db"))
    store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api:src/orders.py#submit",
            title="Submit order",
            content="def submit_order(): return 'accepted'",
            classification=Classification.INTERNAL,
            allowed_groups={"orders"},
            tags={"orders", "submit"},
            authoritative=True,
        )
    )
    principal = Principal(
        user_id="developer",
        groups={"orders"},
        scopes={"context:read"},
    )
    manifest = ContextEngine(
        store,
        Settings(database_path=store.path, audit_hmac_key="quality-key"),
    ).build(
        ContextRequest(
            task="Update submit order behaviour",
            profile=ContextProfile.GENERATION,
            repository="orders/api",
            changed_resource_ids=["repo:orders/api:src/orders.py#submit"],
        ),
        principal,
    )

    assert manifest.quality is not None
    assert manifest.quality.overall_score >= 0.7
    assert manifest.quality.permission_integrity.value == 1.0
    assert manifest.quality.provenance.value == 1.0
    audit = store.audit_records(manifest.request_id)[0]["record"]
    assert audit["context_quality"]["overall_score"] == manifest.quality.overall_score
