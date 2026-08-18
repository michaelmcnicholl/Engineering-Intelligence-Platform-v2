import pytest

from engineering_intelligence.config import Settings
from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.domain.models import Classification, DocumentIn, Principal
from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
from engineering_intelligence.memory.maintenance import MemoryMaintenanceService
from engineering_intelligence.persistence.sqlite.store import SQLiteStore
from engineering_intelligence.skills.builtin import build_default_registry
from engineering_intelligence.skills.registry import SkillPermissionError


def _registry(tmp_path):
    store = SQLiteStore(str(tmp_path / "skills.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="skills-key")
    store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:catalog/api:src/catalog.py#lookup",
            title="Catalogue lookup",
            content="def lookup(): return []",
            classification=Classification.INTERNAL,
            allowed_groups={"catalogue"},
            tags={"catalogue", "lookup"},
        )
    )
    return build_default_registry(
        context_engine=ContextEngine(store, settings),
        brief_builder=EngineeringBriefBuilder(store, settings),
        maintenance=MemoryMaintenanceService(store, settings),
    )


def test_skills_are_discoverable_and_context_skill_executes(tmp_path):
    registry = _registry(tmp_path)
    assert [item.name for item in registry.manifests()] == [
        "context.build",
        "graph.explain",
        "graph.path",
        "graph.query",
        "graph.report",
        "memory.brief",
        "memory.maintain",
        "okf.export",
        "okf.import",
        "okf.validate",
    ]
    principal = Principal(
        user_id="developer",
        groups={"catalogue"},
        scopes={"context:read"},
    )
    result = registry.execute(
        "context.build",
        {
            "task": "Change catalogue lookup",
            "profile": "generation",
            "repository": "catalog/api",
            "changed_resource_ids": ["repo:catalog/api:src/catalog.py#lookup"],
        },
        principal,
    )
    assert result.output["items"][0]["resource_id"].endswith("#lookup")
    assert result.output["quality"]["permission_integrity"]["value"] == 1.0


def test_skill_registry_enforces_manifest_scopes(tmp_path):
    registry = _registry(tmp_path)
    principal = Principal(user_id="developer", groups={"catalogue"}, scopes=set())
    with pytest.raises(SkillPermissionError):
        registry.execute(
            "context.build",
            {"task": "Read catalogue", "profile": "generation"},
            principal,
        )
