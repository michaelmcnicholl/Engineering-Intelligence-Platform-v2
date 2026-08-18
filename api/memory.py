from fastapi import APIRouter, Depends, HTTPException

from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import (
    get_brief_builder,
    get_memory_maintenance,
    get_store,
)
from engineering_intelligence.domain.models import (
    EngineeringBrief,
    EngineeringBriefRequest,
    MemoryConsolidationRequest,
    MemoryConsolidationResult,
    MemoryIndex,
    MemoryLinkIn,
    MemoryMaintenanceReport,
    MemoryMaintenanceRequest,
    MemoryMaintenanceStatus,
    MemoryObject,
    MemoryObjectIn,
    MemoryObservation,
    MemoryObservationIn,
    MemorySearchItem,
    MemorySearchRequest,
    Principal,
)
from engineering_intelligence.memory.service import MemoryService
from engineering_intelligence.security.auth import get_principal

router = APIRouter(prefix="/v1/memory", tags=["engineering-memory"])


def _require_read(principal: Principal) -> None:
    if not ({"memory:read", "context:read"} & principal.scopes):
        raise HTTPException(status_code=403, detail="Missing memory:read or context:read scope")


@router.post("/observations", response_model=MemoryObservation)
def record_observation(
    payload: MemoryObservationIn, principal: Principal = Depends(get_principal)
):
    if "memory:write" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing memory:write scope")
    return MemoryService(get_store(), get_settings()).observe(payload, principal)


@router.post("/consolidate", response_model=MemoryConsolidationResult)
def consolidate_memory(
    payload: MemoryConsolidationRequest, principal: Principal = Depends(get_principal)
):
    if "memory:write" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing memory:write scope")
    return MemoryService(get_store(), get_settings()).consolidate(payload, principal)


@router.post("/objects", response_model=MemoryObject)
def create_memory(payload: MemoryObjectIn, principal: Principal = Depends(get_principal)):
    if "memory:write" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing memory:write scope")
    return MemoryService(get_store(), get_settings()).create(payload, principal)


@router.post("/links", status_code=204)
def create_memory_link(payload: MemoryLinkIn, principal: Principal = Depends(get_principal)):
    if "memory:write" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing memory:write scope")
    get_store().add_memory_link(payload)


@router.post("/search", response_model=list[MemorySearchItem])
def search_memory(payload: MemorySearchRequest, principal: Principal = Depends(get_principal)):
    _require_read(principal)
    matches = get_store().search_memories(
        payload.query,
        principal,
        repository=payload.repository,
        resource_ids=payload.resource_ids,
        memory_types=payload.memory_types,
        statuses=payload.statuses,
        limit=payload.limit,
    )
    return [
        MemorySearchItem(memory=memory, score=round(score, 5), retrieval_reason=reasons)
        for memory, score, reasons in matches
    ]


@router.post("/brief", response_model=EngineeringBrief)
def build_brief(payload: EngineeringBriefRequest, principal: Principal = Depends(get_principal)):
    _require_read(principal)
    return get_brief_builder().build(payload, principal)


@router.post("/maintenance/status", response_model=MemoryMaintenanceStatus)
def memory_maintenance_status(
    payload: MemoryMaintenanceRequest,
    principal: Principal = Depends(get_principal),
):
    _require_read(principal)
    return get_memory_maintenance().check_due(payload)


@router.post("/maintenance", response_model=MemoryMaintenanceReport)
def run_memory_maintenance(
    payload: MemoryMaintenanceRequest,
    principal: Principal = Depends(get_principal),
):
    if "memory:admin" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing memory:admin scope")
    return get_memory_maintenance().run(payload, principal)


@router.post("/index", response_model=MemoryIndex | None)
def read_memory_index(
    payload: MemoryMaintenanceRequest,
    principal: Principal = Depends(get_principal),
):
    _require_read(principal)
    return get_memory_maintenance().get_index(payload, principal)


@router.get("/objects/{memory_key}", response_model=MemoryObject)
def read_memory(memory_key: str, principal: Principal = Depends(get_principal)):
    _require_read(principal)
    try:
        memory = get_store().get_memory(memory_key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Memory not found") from exc
    if not get_store()._is_memory_accessible(memory, principal):
        raise HTTPException(status_code=403, detail="Principal lacks memory entitlement")
    return memory


@router.get("/objects/{memory_key}/timeline", response_model=list[MemoryObject])
def read_memory_timeline(memory_key: str, principal: Principal = Depends(get_principal)):
    _require_read(principal)
    return get_store().memory_timeline(memory_key, principal)


@router.get("/statistics")
def memory_statistics(principal: Principal = Depends(get_principal)):
    _require_read(principal)
    return get_store().memory_statistics(principal)
