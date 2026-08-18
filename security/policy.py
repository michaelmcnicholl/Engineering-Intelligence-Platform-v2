from __future__ import annotations

from dataclasses import dataclass

from engineering_intelligence.domain.models import (
    Classification,
    ContextRequest,
    Document,
    MemoryObject,
    Principal,
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason: str


class PolicyEngine:
    version = "poc-policy-1.0"

    MODEL_LIMITS = {
        "external": Classification.CONFIDENTIAL,
        "enterprise": Classification.RESTRICTED,
        "local": Classification.RESTRICTED,
    }

    def authorise_request(self, principal: Principal, request: ContextRequest) -> PolicyDecision:
        if "context:read" not in principal.scopes:
            return PolicyDecision(False, "Missing context:read scope")
        if request.purpose not in {"software_delivery", "code_review", "testing", "architecture"}:
            return PolicyDecision(False, "Purpose is not approved")
        return PolicyDecision(True, "Approved")

    def authorise_document(self, principal: Principal, document: Document) -> PolicyDecision:
        if document.classification == Classification.PROHIBITED:
            return PolicyDecision(False, "Prohibited content is never model context")
        if document.allowed_groups and not document.allowed_groups.intersection(principal.groups):
            return PolicyDecision(False, "Principal lacks source entitlement")
        allowed_level = self.MODEL_LIMITS[principal.model_class]
        if document.classification.rank > allowed_level.rank:
            return PolicyDecision(False, f"{principal.model_class} model cannot receive this classification")
        return PolicyDecision(True, "Approved")

    def authorise_memory(self, principal: Principal, memory: MemoryObject) -> PolicyDecision:
        if memory.classification == Classification.PROHIBITED:
            return PolicyDecision(False, "Prohibited memory is never model context")
        if memory.allowed_groups and not memory.allowed_groups.intersection(principal.groups):
            return PolicyDecision(False, "Principal lacks memory evidence entitlement")
        allowed_level = self.MODEL_LIMITS[principal.model_class]
        if memory.classification.rank > allowed_level.rank:
            return PolicyDecision(False, f"{principal.model_class} model cannot receive this classification")
        return PolicyDecision(True, "Approved")
