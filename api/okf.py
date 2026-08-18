from fastapi import APIRouter, Depends, HTTPException

from engineering_intelligence.dependencies import get_okf_service
from engineering_intelligence.domain.models import Principal
from engineering_intelligence.okf.models import (
    OKFBundlePayload,
    OKFExportRequest,
    OKFExportResult,
    OKFImportRequest,
    OKFImportResult,
    OKFValidationReport,
)
from engineering_intelligence.security.auth import get_principal

router = APIRouter(prefix="/v1/okf", tags=["open-knowledge-format"])


@router.post("/validate", response_model=OKFValidationReport)
def validate_okf(
    payload: OKFBundlePayload,
    principal: Principal = Depends(get_principal),
):
    if not ({"context:read", "memory:read", "okf:read"} & principal.scopes):
        raise HTTPException(status_code=403, detail="Missing OKF read scope")
    return get_okf_service().validate(payload)


@router.post("/import", response_model=OKFImportResult)
def import_okf(
    payload: OKFImportRequest,
    principal: Principal = Depends(get_principal),
):
    if not ({"memory:write", "okf:write"} & principal.scopes):
        raise HTTPException(status_code=403, detail="Missing OKF write scope")
    try:
        return get_okf_service().import_bundle(payload, principal)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/export", response_model=OKFExportResult)
def export_okf(
    payload: OKFExportRequest,
    principal: Principal = Depends(get_principal),
):
    if not ({"context:read", "memory:read", "okf:read"} & principal.scopes):
        raise HTTPException(status_code=403, detail="Missing OKF read scope")
    return get_okf_service().export_memories(payload, principal)
