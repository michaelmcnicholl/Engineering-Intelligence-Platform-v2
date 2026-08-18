from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

from engineering_intelligence.config import Settings
from engineering_intelligence.context.quality import ContextQualityEvaluator
from engineering_intelligence.context.routing import ModelRouter
from engineering_intelligence.domain.models import (
    Classification,
    ContextItem,
    ContextManifest,
    ContextProfile,
    ContextRequest,
    Document,
    MemoryContextItem,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.persistence.interfaces import ContextStore
from engineering_intelligence.security.policy import PolicyEngine
from engineering_intelligence.security.redaction import Redactor


class ContextEngine:
    DEFAULTS = {
        ContextProfile.GENERATION: {"max_tokens": 16_000, "graph_depth": 1, "memory_share": 0.25},
        ContextProfile.VERIFICATION: {"max_tokens": 32_000, "graph_depth": 3, "memory_share": 0.35},
    }
    PROFILE_MEMORY_TYPES = {
        ContextProfile.GENERATION: {
            MemoryType.ARCHITECTURE_DECISION,
            MemoryType.ENGINEERING_PATTERN,
            MemoryType.OWNERSHIP,
            MemoryType.INTERFACE_CONTRACT,
            MemoryType.BUSINESS_CAPABILITY,
            MemoryType.CONTROL,
            MemoryType.REPOSITORY_PROFILE,
        },
        ContextProfile.VERIFICATION: set(MemoryType),
    }

    def __init__(
        self,
        store: ContextStore,
        settings: Settings,
        *,
        policy: PolicyEngine | None = None,
        redactor: Redactor | None = None,
        router: ModelRouter | None = None,
        quality: ContextQualityEvaluator | None = None,
    ):
        self.store = store
        self.settings = settings
        self.policy = policy or PolicyEngine()
        self.redactor = redactor or Redactor()
        self.router = router or ModelRouter()
        self.quality = quality or ContextQualityEvaluator()

    @staticmethod
    def estimate_tokens(text: str) -> int:
        return max(1, (len(text) + 3) // 4)

    def build(self, request: ContextRequest, principal: Principal) -> ContextManifest:
        request_decision = self.policy.authorise_request(principal, request)
        if not request_decision.allowed:
            raise PermissionError(request_decision.reason)

        defaults = self.DEFAULTS[request.profile]
        max_tokens = min(request.max_tokens or defaults["max_tokens"], 64_000)
        graph_depth = min(request.graph_depth or defaults["graph_depth"], 5)
        query = " ".join(
            value
            for value in [request.task, request.repository, request.ticket_id, *request.changed_resource_ids]
            if value
        )

        memory_items: list[MemoryContextItem] = []
        selected_memories = []
        memory_tokens = 0
        omitted = 0
        highest = Classification.PUBLIC
        warnings: list[str] = []
        if request.include_memories:
            memory_budget = min(
                request.max_memory_tokens or int(max_tokens * defaults["memory_share"]),
                max_tokens,
            )
            memory_types = request.memory_types or self.PROFILE_MEMORY_TYPES[request.profile]
            matches = self.store.search_memories(
                query,
                principal,
                repository=request.repository,
                resource_ids=request.changed_resource_ids,
                memory_types=memory_types,
                statuses={MemoryStatus.ACTIVE, MemoryStatus.CONTESTED},
                limit=50,
            )
            for memory, _score, reasons in matches:
                decision = self.policy.authorise_memory(principal, memory)
                if not decision.allowed:
                    omitted += 1
                    continue
                summary, summary_findings = self.redactor.redact(memory.summary)
                detail, detail_findings = self.redactor.redact(memory.detail)
                material = f"{summary}\n{detail}".strip()
                estimated = self.estimate_tokens(material)
                if memory_tokens + estimated > memory_budget:
                    omitted += 1
                    continue
                selected_memories.append(memory)
                memory_items.append(
                    MemoryContextItem(
                        memory_id=memory.id,
                        memory_key=memory.memory_key,
                        memory_type=memory.memory_type,
                        title=memory.title,
                        summary=summary,
                        detail=detail,
                        owner=memory.owner,
                        confidence=memory.confidence,
                        confidence_reason=memory.confidence_reason,
                        status=memory.status,
                        classification=memory.classification,
                        revision=memory.revision,
                        content_hash=memory.content_hash,
                        source_refs=sorted(memory.source_refs),
                        retrieval_reason=reasons,
                        redactions=summary_findings + detail_findings,
                        estimated_tokens=estimated,
                    )
                )
                memory_tokens += estimated
                if memory.classification.rank > highest.rank:
                    highest = memory.classification
            if any(item.status == MemoryStatus.CONTESTED for item in memory_items):
                warnings.append("Contested engineering memories are included and require human review")

        candidate_scores: dict[str, tuple[Document, float, list[str]]] = {}
        for rank, (doc, lexical_score) in enumerate(
            self.store.search(query, principal, limit=50), start=1
        ):
            candidate_scores[doc.id] = (
                doc,
                lexical_score + 1 / (60 + rank),
                ["lexical_relevance"],
            )

        seeds = list(request.seed_document_ids)
        seed_docs = self.store.find_by_resource_ids(request.changed_resource_ids)
        if request.ticket_id:
            seed_docs.extend(self.store.find_by_resource_ids([request.ticket_id]))
        for doc in seed_docs:
            seeds.append(doc.id)
        for seed_id in seeds:
            try:
                doc = self.store.get_document(seed_id)
            except KeyError:
                continue
            decision = self.policy.authorise_document(principal, doc)
            if decision.allowed:
                candidate_scores[doc.id] = (doc, 2.0, ["explicit_seed"])

        for doc, distance, relation in self.store.graph_expand(seeds, principal, graph_depth):
            graph_score = 1.0 / (distance + 1)
            current = candidate_scores.get(doc.id)
            if current:
                candidate_scores[doc.id] = (
                    doc,
                    current[1] + graph_score,
                    sorted(set(current[2] + [f"graph:{relation}:d{distance}"])),
                )
            else:
                candidate_scores[doc.id] = (
                    doc,
                    graph_score,
                    [f"graph:{relation}:d{distance}"],
                )

        ranked = sorted(candidate_scores.values(), key=lambda item: item[1], reverse=True)
        selected: list[ContextItem] = []
        selected_documents: list[Document] = []
        document_tokens = 0
        document_budget = max(0, max_tokens - memory_tokens)

        for doc, score, reasons in ranked:
            decision = self.policy.authorise_document(principal, doc)
            if not decision.allowed:
                omitted += 1
                continue
            redacted, findings = self.redactor.redact(doc.content)
            estimated = self.estimate_tokens(redacted)
            if document_tokens + estimated > document_budget:
                omitted += 1
                continue
            selected_documents.append(doc)
            selected.append(
                ContextItem(
                    document_id=doc.id,
                    source=doc.source,
                    resource_id=doc.resource_id,
                    title=doc.title,
                    content=redacted,
                    score=round(score, 5),
                    classification=doc.classification,
                    revision=doc.revision,
                    content_hash=doc.content_hash,
                    retrieval_reason=reasons,
                    redactions=findings,
                    estimated_tokens=estimated,
                )
            )
            document_tokens += estimated
            if doc.classification.rank > highest.rank:
                highest = doc.classification

        if not selected and not memory_items:
            warnings.append("No authorised context or engineering memory matched this request")
        if omitted:
            warnings.append(f"{omitted} candidate items were omitted by policy or token budget")

        total_tokens = document_tokens + memory_tokens
        quality = self.quality.evaluate(
            request=request,
            documents=selected_documents,
            document_items=selected,
            memories=selected_memories,
            memory_items=memory_items,
            token_budget=max_tokens,
            total_tokens=total_tokens,
            omitted_items=omitted,
        )
        warnings.extend(value for value in quality.warnings if value not in warnings)
        route = self.router.route(principal, request, highest, total_tokens)
        manifest_material = {
            "principal": principal.user_id,
            "profile": request.profile.value,
            "purpose": request.purpose,
            "items": [(item.document_id, item.content_hash, item.revision) for item in selected],
            "memories": [
                (item.memory_key, item.content_hash, item.revision, item.confidence)
                for item in memory_items
            ],
            "policy": self.policy.version,
        }
        context_hash = hashlib.sha256(
            json.dumps(manifest_material, sort_keys=True).encode()
        ).hexdigest()
        request_id = str(uuid4())
        manifest = ContextManifest(
            request_id=request_id,
            created_at=datetime.now(timezone.utc),
            principal_id=principal.user_id,
            profile=request.profile,
            purpose=request.purpose,
            model_route=route,
            total_estimated_tokens=total_tokens,
            omitted_items=omitted,
            policy_version=self.policy.version,
            items=selected,
            memory_items=memory_items,
            context_hash=context_hash,
            quality=quality,
            warnings=warnings,
        )
        self.store.append_audit(
            request_id,
            {
                "event": "context_manifest_created",
                "principal_id": principal.user_id,
                "groups": sorted(principal.groups),
                "purpose": request.purpose,
                "profile": request.profile.value,
                "context_hash": context_hash,
                "source_refs": [
                    f"{item.source}:{item.resource_id}@{item.revision}" for item in selected
                ],
                "memory_keys": [item.memory_key for item in memory_items],
                "memory_source_refs": sorted(
                    {source for item in memory_items for source in item.source_refs}
                ),
                "classifications": sorted(
                    {item.classification.value for item in selected}
                    | {item.classification.value for item in memory_items}
                ),
                "redaction_counts": _redaction_counts(selected, memory_items),
                "model_route": route.model_dump(),
                "estimated_tokens": total_tokens,
                "document_tokens": document_tokens,
                "memory_tokens": memory_tokens,
                "context_quality": quality.model_dump(),
                "correlation_id": principal.correlation_id,
            },
            self.settings.audit_hmac_key,
        )
        return manifest


def _redaction_counts(items: list[ContextItem], memories: list[MemoryContextItem]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in [
        finding
        for item in [*items, *memories]
        for finding in item.redactions
    ]:
        counts[finding.category] = counts.get(finding.category, 0) + finding.count
    return counts


# Compatibility alias for pre-1.0 integrations. New callers should use ContextEngine.
ContextBuilder = ContextEngine
