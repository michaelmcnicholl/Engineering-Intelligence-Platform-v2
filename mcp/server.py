from __future__ import annotations

import os

from mcp.server.fastmcp import FastMCP

from engineering_intelligence.dependencies import get_brief_builder, get_context_engine
from engineering_intelligence.domain.models import (
    ContextProfile,
    ContextRequest,
    EngineeringBriefRequest,
    Principal,
)

mcp = FastMCP(
    "Engineering Intelligence Platform",
    stateless_http=True,
    json_response=True,
    host="0.0.0.0",
    port=8001,
)


def _principal(user_id: str, groups: list[str], model_class: str) -> Principal:
    # POC transport shim. Production must derive this from validated OAuth claims,
    # not model-supplied tool arguments.
    return Principal(
        user_id=user_id,
        groups=set(groups),
        scopes={"context:read"},
        model_class=model_class,
    )


@mcp.tool()
def build_generation_context(
    task: str,
    user_id: str,
    groups: list[str],
    repository: str = "",
    ticket_id: str = "",
    changed_resource_ids: list[str] | None = None,
    model_class: str = "enterprise",
    max_tokens: int = 16000,
) -> dict:
    """Build a lean, authorised and redacted context manifest for code generation."""
    request = ContextRequest(
        task=task,
        profile=ContextProfile.GENERATION,
        repository=repository or None,
        ticket_id=ticket_id or None,
        changed_resource_ids=changed_resource_ids or [],
        max_tokens=max_tokens,
    )
    return get_context_engine().build(
        request, _principal(user_id, groups, model_class)
    ).model_dump(mode="json")


@mcp.tool()
def build_verification_context(
    task: str,
    user_id: str,
    groups: list[str],
    repository: str = "",
    ticket_id: str = "",
    changed_resource_ids: list[str] | None = None,
    model_class: str = "enterprise",
    max_tokens: int = 32000,
) -> dict:
    """Build broad, risk-focused context for review, testing and compliance verification."""
    request = ContextRequest(
        task=task,
        profile=ContextProfile.VERIFICATION,
        repository=repository or None,
        ticket_id=ticket_id or None,
        changed_resource_ids=changed_resource_ids or [],
        max_tokens=max_tokens,
        purpose="code_review",
    )
    return get_context_engine().build(
        request, _principal(user_id, groups, model_class)
    ).model_dump(mode="json")


@mcp.tool()
def build_engineering_memory_brief(
    task: str,
    user_id: str,
    groups: list[str],
    repository: str = "",
    ticket_id: str = "",
    changed_resource_ids: list[str] | None = None,
    model_class: str = "enterprise",
) -> dict:
    """Explain what the engineering estate already knows before a proposed change."""
    principal = _principal(user_id, groups, model_class)
    principal.scopes.add("memory:read")
    request = EngineeringBriefRequest(
        task=task,
        repository=repository or None,
        ticket_id=ticket_id or None,
        changed_resource_ids=changed_resource_ids or [],
    )
    return get_brief_builder().build(
        request, principal
    ).model_dump(mode="json")


if __name__ == "__main__":
    transport = os.getenv("MCP_TRANSPORT", "streamable-http")
    mcp.run(transport=transport)
