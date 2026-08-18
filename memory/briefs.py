from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from uuid import uuid4

from engineering_intelligence.config import Settings
from engineering_intelligence.domain.models import (
    EngineeringBrief,
    EngineeringBriefRequest,
    EngineeringBriefSection,
    MemorySearchItem,
    MemoryStatus,
    MemoryType,
    Principal,
)
from engineering_intelligence.persistence.interfaces import ContextStore


class EngineeringBriefBuilder:
    SECTIONS = [
        (
            "Decisions and constraints",
            "Approved architectural decisions and mandatory controls that shape the change.",
            {MemoryType.ARCHITECTURE_DECISION, MemoryType.CONTROL},
        ),
        (
            "Previous failures and lessons",
            "Incidents, review lessons and failure patterns that should not be repeated.",
            {MemoryType.INCIDENT_LESSON, MemoryType.REVIEW_LESSON},
        ),
        (
            "Engineering patterns and contracts",
            "Established implementation patterns and legacy or current interface contracts.",
            {MemoryType.ENGINEERING_PATTERN, MemoryType.INTERFACE_CONTRACT},
        ),
        (
            "Ownership and business purpose",
            "Teams, owners, business capabilities and workflow context related to the change.",
            {
                MemoryType.OWNERSHIP,
                MemoryType.BUSINESS_CAPABILITY,
                MemoryType.REPOSITORY_PROFILE,
                MemoryType.WORKFLOW,
            },
        ),
    ]

    def __init__(self, store: ContextStore, settings: Settings):
        self.store = store
        self.settings = settings

    def build(self, request: EngineeringBriefRequest, principal: Principal) -> EngineeringBrief:
        query = " ".join(
            value
            for value in [request.task, request.repository, request.ticket_id, *request.changed_resource_ids]
            if value
        )
        sections: list[EngineeringBriefSection] = []
        memory_keys: set[str] = set()
        source_refs: set[str] = set()
        for name, description, memory_types in self.SECTIONS:
            matches = self.store.search_memories(
                query,
                principal,
                repository=request.repository,
                resource_ids=request.changed_resource_ids,
                memory_types=memory_types,
                limit=request.limit_per_section,
            )
            items = [
                MemorySearchItem(
                    memory=memory,
                    score=round(score, 5),
                    retrieval_reason=reasons,
                )
                for memory, score, reasons in matches
            ]
            sections.append(EngineeringBriefSection(name=name, description=description, items=items))
            for item in items:
                memory_keys.add(item.memory.memory_key)
                source_refs.update(item.memory.source_refs)

        warnings = []
        if not memory_keys:
            warnings.append("No engineering memories matched this change")
        contested = [
            item.memory.title
            for section in sections
            for item in section.items
            if item.memory.status == MemoryStatus.CONTESTED
        ]
        if contested:
            warnings.append(f"{len(contested)} matched memories are contested and require human review")
        headline = (
            f"Enterprise engineering memory found {len(memory_keys)} relevant memory object(s) "
            f"from {len(source_refs)} evidence reference(s)."
        )
        request_id = str(uuid4())
        brief = EngineeringBrief(
            request_id=request_id,
            created_at=datetime.now(timezone.utc),
            principal_id=principal.user_id,
            task=request.task,
            repository=request.repository,
            headline=headline,
            sections=sections,
            source_count=len(source_refs),
            memory_count=len(memory_keys),
            warnings=warnings,
        )
        self.store.append_audit(
            request_id,
            {
                "event": "engineering_memory_brief_created",
                "principal_id": principal.user_id,
                "task_hash": hashlib.sha256(request.task.encode()).hexdigest(),
                "repository": request.repository,
                "memory_keys": sorted(memory_keys),
                "source_refs": sorted(source_refs),
            },
            self.settings.audit_hmac_key,
        )
        return brief
