from fastapi import APIRouter, Depends, HTTPException

from engineering_intelligence.dependencies import get_context_engine, get_store
from engineering_intelligence.domain.models import (
    ContextManifest,
    ContextRequest,
    Document,
    DocumentIn,
    EdgeIn,
    Principal,
)
from engineering_intelligence.security.auth import get_principal

router = APIRouter(prefix="/v1", tags=["context"])


@router.post("/documents", response_model=Document)
def ingest_document(
    payload: DocumentIn,
    principal: Principal = Depends(get_principal),
):
    if "context:write" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing context:write scope")
    return get_store().upsert_document(payload)


@router.post("/edges", status_code=204)
def create_edge(payload: EdgeIn, principal: Principal = Depends(get_principal)):
    if "context:write" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing context:write scope")
    get_store().add_edge(payload)


@router.post("/context/build", response_model=ContextManifest)
def build_context(payload: ContextRequest, principal: Principal = Depends(get_principal)):
    try:
        return get_context_engine().build(payload, principal)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/audit/{request_id}")
def read_audit(request_id: str, principal: Principal = Depends(get_principal)):
    if "audit:read" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing audit:read scope")
    return {"request_id": request_id, "records": get_store().audit_records(request_id)}
