from __future__ import annotations

from datetime import datetime, timezone
from statistics import fmean

from engineering_intelligence.domain.models import (
    ContextItem,
    ContextQualityReport,
    ContextQualityScore,
    ContextRequest,
    Document,
    MemoryContextItem,
    MemoryObject,
)


class ContextQualityEvaluator:
    """Scores a context package using evidence available before model invocation.

    The interface is deliberately small: callers provide the request, the selected
    evidence and the token outcome. The evaluator owns the scoring rules and can be
    replaced by an empirically calibrated implementation without changing ContextEngine.
    """

    def evaluate(
        self,
        *,
        request: ContextRequest,
        documents: list[Document],
        document_items: list[ContextItem],
        memories: list[MemoryObject],
        memory_items: list[MemoryContextItem],
        token_budget: int,
        total_tokens: int,
        omitted_items: int,
    ) -> ContextQualityReport:
        freshness = self._freshness(documents, memories)
        authority = self._authority(documents, memories)
        coverage = self._coverage(request, document_items, memories)
        confidence = self._confidence(document_items, memories)
        provenance = self._provenance(document_items, memory_items)
        token_efficiency = self._token_efficiency(
            selected=len(document_items) + len(memory_items),
            omitted=omitted_items,
            used=total_tokens,
            budget=token_budget,
        )
        permission_integrity = ContextQualityScore(
            value=1.0,
            reason="Every selected item passed pre-retrieval and final policy checks",
        )
        weighted = (
            freshness.value * 0.12
            + authority.value * 0.17
            + coverage.value * 0.22
            + confidence.value * 0.15
            + provenance.value * 0.14
            + token_efficiency.value * 0.10
            + permission_integrity.value * 0.10
        )
        score = round(max(0.0, min(1.0, weighted)), 4)
        if score >= 0.85:
            grade = "excellent"
        elif score >= 0.70:
            grade = "good"
        elif score >= 0.50:
            grade = "limited"
        else:
            grade = "insufficient"
        warnings: list[str] = []
        if coverage.value < 0.6:
            warnings.append("Context coverage is below the recommended threshold")
        if freshness.value < 0.6:
            warnings.append("A material proportion of the context may be stale")
        if authority.value < 0.6:
            warnings.append("The package relies heavily on non-authoritative evidence")
        if grade == "insufficient":
            warnings.append("Require additional retrieval or human review before generation")
        return ContextQualityReport(
            overall_score=score,
            grade=grade,
            freshness=freshness,
            authority=authority,
            coverage=coverage,
            confidence=confidence,
            provenance=provenance,
            token_efficiency=token_efficiency,
            permission_integrity=permission_integrity,
            warnings=warnings,
        )

    @staticmethod
    def _freshness(documents: list[Document], memories: list[MemoryObject]) -> ContextQualityScore:
        now = datetime.now(timezone.utc)
        dates = [item.updated_at for item in documents] + [item.updated_at for item in memories]
        if not dates:
            return ContextQualityScore(value=0.0, reason="No evidence was selected")

        def score(value: datetime) -> float:
            age = max(0, (now - value).days)
            if age <= 7:
                return 1.0
            if age <= 30:
                return 0.9
            if age <= 90:
                return 0.75
            if age <= 365:
                return 0.55
            return 0.35

        value = round(fmean(score(item) for item in dates), 4)
        return ContextQualityScore(
            value=value,
            reason=f"Average freshness across {len(dates)} selected evidence items",
        )

    @staticmethod
    def _authority(documents: list[Document], memories: list[MemoryObject]) -> ContextQualityScore:
        values = [1.0 if item.authoritative else 0.55 for item in documents]
        values.extend(min(1.0, max(0.0, item.confidence)) for item in memories)
        if not values:
            return ContextQualityScore(value=0.0, reason="No evidence was selected")
        value = round(fmean(values), 4)
        return ContextQualityScore(
            value=value,
            reason="Based on source authority and consolidated memory confidence",
        )

    @staticmethod
    def _coverage(
        request: ContextRequest,
        document_items: list[ContextItem],
        memories: list[MemoryObject],
    ) -> ContextQualityScore:
        if not document_items and not memories:
            return ContextQualityScore(value=0.0, reason="No matching authorised context")
        checks: list[bool] = []
        resources = {item.resource_id for item in document_items}
        memory_resources = {value for item in memories for value in item.resource_ids}
        memory_repositories = {value for item in memories for value in item.repository_ids}
        if request.changed_resource_ids:
            checks.append(any(value in resources or value in memory_resources for value in request.changed_resource_ids))
        if request.ticket_id:
            checks.append(request.ticket_id in resources or request.ticket_id in memory_resources)
        if request.repository:
            checks.append(
                request.repository in memory_repositories
                or any(request.repository in value for value in resources)
            )
        checks.append(bool(document_items or memories))
        value = round(sum(checks) / len(checks), 4)
        return ContextQualityScore(
            value=value,
            reason=f"Satisfied {sum(checks)} of {len(checks)} task coverage checks",
        )

    @staticmethod
    def _confidence(
        document_items: list[ContextItem], memories: list[MemoryObject]
    ) -> ContextQualityScore:
        values = [min(1.0, max(0.0, item.score / 2.0)) for item in document_items]
        values.extend(item.confidence for item in memories)
        if not values:
            return ContextQualityScore(value=0.0, reason="No ranked evidence was selected")
        value = round(fmean(values), 4)
        return ContextQualityScore(
            value=value,
            reason="Combined retrieval relevance and memory confidence",
        )

    @staticmethod
    def _provenance(
        documents: list[ContextItem], memories: list[MemoryContextItem]
    ) -> ContextQualityScore:
        items = [
            bool(item.source and item.resource_id and item.revision and item.content_hash)
            for item in documents
        ]
        items.extend(
            bool(item.memory_key and item.revision and item.content_hash and item.source_refs)
            for item in memories
        )
        if not items:
            return ContextQualityScore(value=0.0, reason="No provenance-bearing evidence was selected")
        value = round(sum(items) / len(items), 4)
        return ContextQualityScore(
            value=value,
            reason=f"{sum(items)} of {len(items)} selected items have complete provenance",
        )

    @staticmethod
    def _token_efficiency(
        *, selected: int, omitted: int, used: int, budget: int
    ) -> ContextQualityScore:
        if selected == 0:
            return ContextQualityScore(value=0.0, reason="No token budget was converted into context")
        candidate_count = selected + omitted
        selection_precision = selected / candidate_count if candidate_count else 1.0
        utilisation = used / max(1, budget)
        saturation_penalty = max(0.0, utilisation - 0.95) * 2.0
        value = max(0.0, min(1.0, 0.65 + 0.35 * selection_precision - saturation_penalty))
        return ContextQualityScore(
            value=round(value, 4),
            reason=(
                f"Selected {selected} of {candidate_count} candidates using "
                f"{used} of {budget} available tokens"
            ),
        )
