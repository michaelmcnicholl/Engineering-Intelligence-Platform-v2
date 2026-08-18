from datetime import date

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import Classification, Principal
from engineering_intelligence.okf.models import (
    OKFBundlePayload,
    OKFExportRequest,
    OKFImportRequest,
)
from engineering_intelligence.okf.parser import validate_bundle
from engineering_intelligence.okf.service import OKFService
from engineering_intelligence.persistence.sqlite.store import SQLiteStore


def _bundle():
    return OKFBundlePayload(files={
        "index.md": "---\nokf_version: '0.2'\n---\n\n# Engineering Knowledge\n",
        "decisions/retries.md": """---
type: Architecture Decision
title: Retry strategy
description: Retries are asynchronous and idempotent.
resource: repo:orders/api:docs/adr/001-retries.md
tags: [orders, reliability]
status: stable
generated: {by: process:adr-export, at: 2026-08-16T10:00:00Z}
verified: {by: human:architect-1, at: 2026-08-16T11:00:00Z}
stale_after: 2027-01-01
sources:
  - id: adr-source
    resource: repo:orders/api:docs/adr/001-retries.md
    title: ADR 001
    author: human:architect-1
    last_modified: 2026-08-16
---

# Decision
Use asynchronous retries. See the [orders API](../contracts/orders.md).[^adr-source]

[^adr-source]: ADR 001
""",
        "contracts/orders.md": """---
type: Interface Contract
title: Orders API
description: Contract for order submission.
status: stable
generated: {by: process:openapi-export, at: 2026-08-16T10:00:00Z}
verified:
  - {by: process:contract-test, at: 2026-08-16T12:00:00Z}
---

# Schema
POST /orders
""",
    })


def _principal():
    return Principal(
        user_id="developer",
        groups={"orders"},
        scopes={"context:read", "memory:read", "memory:write"},
    )


def test_okf_v02_parses_trust_lifecycle_and_links():
    report, concepts = validate_bundle(_bundle(), today=date(2026, 8, 17))
    assert report.conformant
    assert report.concept_count == 2
    decision = next(item for item in concepts if item.type == "Architecture Decision")
    assert decision.trust_tier.value == "human-reviewed"
    assert not decision.is_stale(date(2026, 8, 17))
    assert decision.links == ["contracts/orders.md"]


def test_okf_attested_computation_requires_runtime():
    bundle = OKFBundlePayload(files={
        "computations/revenue.md": """---
type: Attested Computation
title: Revenue
---

# Computation
```sql
select 1
```
"""
    })
    report, _ = validate_bundle(bundle)
    assert not report.conformant
    assert any("requires runtime" in issue.message for issue in report.issues)


def test_okf_import_creates_documents_memories_and_graph_links(tmp_path):
    store = SQLiteStore(str(tmp_path / "okf.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="okf-key")
    service = OKFService(store, settings)
    result = service.import_bundle(
        OKFImportRequest(
            bundle=_bundle(),
            repository_id="orders/api",
            classification=Classification.INTERNAL,
            allowed_groups={"orders"},
        ),
        _principal(),
    )
    assert result.documents_upserted == 2
    assert result.memories_upserted == 2
    assert result.graph_links_added == 1
    assert result.trust_tiers["human-reviewed"] == 1
    memory = store.get_memory("okf:decisions/retries")
    assert memory.title == "Retry strategy"
    assert memory.confidence > 0.8
    docs = store.search("retry strategy", _principal(), limit=10)
    assert any(doc.resource_id.startswith("repo:orders/api") for doc, _ in docs)


def test_okf_export_is_portable_and_does_not_export_internal_confidence_score(tmp_path):
    store = SQLiteStore(str(tmp_path / "okf-export.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="okf-key")
    service = OKFService(store, settings)
    service.import_bundle(
        OKFImportRequest(
            bundle=_bundle(),
            repository_id="orders/api",
            allowed_groups={"orders"},
        ),
        _principal(),
    )
    exported = service.export_memories(OKFExportRequest(query="retry", repository="orders/api"), _principal())
    assert exported.concept_count >= 1
    assert "index.md" in exported.bundle.files
    concept_text = next(text for path, text in exported.bundle.files.items() if path.startswith("memories/"))
    assert "eip_memory_key:" in concept_text
    assert "confidence:" not in concept_text
    report, _ = validate_bundle(exported.bundle)
    assert report.conformant


def test_okf_skills_are_registered(tmp_path):
    from engineering_intelligence.context.engine import ContextEngine
    from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
    from engineering_intelligence.memory.maintenance import MemoryMaintenanceService
    from engineering_intelligence.skills.builtin import build_default_registry

    store = SQLiteStore(str(tmp_path / "okf-skills.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="okf-key")
    registry = build_default_registry(
        context_engine=ContextEngine(store, settings),
        brief_builder=EngineeringBriefBuilder(store, settings),
        maintenance=MemoryMaintenanceService(store, settings),
        okf_service=OKFService(store, settings),
    )
    names = {item.name for item in registry.manifests()}
    assert {"okf.validate", "okf.import", "okf.export"}.issubset(names)


def test_okf_sdk_local_round_trip(tmp_path):
    from engineering_intelligence.context.engine import ContextEngine
    from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
    from engineering_intelligence.sdk import EngineeringIntelligenceClient, LocalAdapter

    store = SQLiteStore(str(tmp_path / "okf-sdk.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="okf-key")
    client = EngineeringIntelligenceClient(LocalAdapter(
        engine=ContextEngine(store, settings),
        brief_builder=EngineeringBriefBuilder(store, settings),
        memory_store=store,
        principal=_principal(),
    ))
    report = client.okf_validate(_bundle())
    assert report.conformant
    imported = client.okf_import({
        "bundle": _bundle().model_dump(mode="json"),
        "repository_id": "orders/api",
        "allowed_groups": ["orders"],
    })
    assert imported.memories_upserted == 2
    exported = client.okf_export({"query": "retry", "repository": "orders/api"})
    assert exported.concept_count >= 1
