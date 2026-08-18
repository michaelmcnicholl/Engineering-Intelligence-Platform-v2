from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engineering_intelligence.dependencies import get_skill_registry
from engineering_intelligence.domain.models import Principal
from engineering_intelligence.security.auth import get_principal
from engineering_intelligence.skills.models import SkillManifest, SkillResult
from engineering_intelligence.skills.registry import SkillPermissionError, UnknownSkillError

router = APIRouter(prefix="/v1/skills", tags=["skills"])


class ExecuteSkillRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("", response_model=list[SkillManifest])
def list_skills(_: Principal = Depends(get_principal)):
    return get_skill_registry().manifests()


@router.post("/{name}/execute", response_model=SkillResult)
def execute_skill(
    name: str,
    request: ExecuteSkillRequest,
    principal: Principal = Depends(get_principal),
):
    try:
        return get_skill_registry().execute(name, request.payload, principal)
    except UnknownSkillError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown skill: {name}") from exc
    except SkillPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
