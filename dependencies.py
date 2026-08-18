from functools import lru_cache

from engineering_intelligence.config import get_settings
from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.graph.service import GraphService
from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
from engineering_intelligence.memory.maintenance import MemoryMaintenanceService
from engineering_intelligence.okf.service import OKFService
from engineering_intelligence.persistence.sqlite.store import SQLiteStore
from engineering_intelligence.skills.builtin import build_default_registry
from engineering_intelligence.skills.registry import SkillRegistry


@lru_cache
def get_store() -> SQLiteStore:
    return SQLiteStore(get_settings().database_path)


@lru_cache
def get_context_engine() -> ContextEngine:
    return ContextEngine(get_store(), get_settings())


@lru_cache
def get_graph_service() -> GraphService:
    return GraphService(get_store())


@lru_cache
def get_brief_builder() -> EngineeringBriefBuilder:
    return EngineeringBriefBuilder(get_store(), get_settings())


@lru_cache
def get_memory_maintenance() -> MemoryMaintenanceService:
    return MemoryMaintenanceService(get_store(), get_settings())


@lru_cache
def get_okf_service() -> OKFService:
    return OKFService(get_store(), get_settings())


@lru_cache
def get_skill_registry() -> SkillRegistry:
    return build_default_registry(
        context_engine=get_context_engine(),
        brief_builder=get_brief_builder(),
        maintenance=get_memory_maintenance(),
        graph_service=get_graph_service(),
        okf_service=get_okf_service(),
    )
