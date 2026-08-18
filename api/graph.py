from fastapi import APIRouter, Depends, HTTPException

from engineering_intelligence.dependencies import get_graph_service
from engineering_intelligence.domain.models import (
    GraphExplainRequest,
    GraphExplainResponse,
    GraphPathRequest,
    GraphPathResponse,
    GraphQueryRequest,
    GraphQueryResponse,
    GraphReport,
    GraphReportRequest,
    Principal,
)
from engineering_intelligence.security.auth import get_principal

router = APIRouter(prefix="/v1/graph", tags=["graph"])


def _require_read(principal: Principal) -> None:
    if "context:read" not in principal.scopes:
        raise HTTPException(status_code=403, detail="Missing context:read scope")


@router.post("/report", response_model=GraphReport)
def graph_report(
    payload: GraphReportRequest,
    principal: Principal = Depends(get_principal),
):
    _require_read(principal)
    return get_graph_service().report(payload, principal)


@router.post("/explain", response_model=GraphExplainResponse)
def graph_explain(
    payload: GraphExplainRequest,
    principal: Principal = Depends(get_principal),
):
    _require_read(principal)
    try:
        return get_graph_service().explain(payload, principal)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown or unauthorised node: {payload.resource_id}") from exc


@router.post("/path", response_model=GraphPathResponse)
def graph_path(
    payload: GraphPathRequest,
    principal: Principal = Depends(get_principal),
):
    _require_read(principal)
    return get_graph_service().path(payload, principal)


@router.post("/query", response_model=GraphQueryResponse)
def graph_query(
    payload: GraphQueryRequest,
    principal: Principal = Depends(get_principal),
):
    _require_read(principal)
    return get_graph_service().query(payload, principal)
