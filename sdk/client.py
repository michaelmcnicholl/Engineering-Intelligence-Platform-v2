from __future__ import annotations

from typing import Protocol

import httpx

from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.domain.models import (
    ContextManifest,
    ContextRequest,
    EngineeringBrief,
    EngineeringBriefRequest,
    GraphExplainRequest,
    GraphExplainResponse,
    GraphPathRequest,
    GraphPathResponse,
    GraphQueryRequest,
    GraphQueryResponse,
    GraphReport,
    GraphReportRequest,
    MemorySearchItem,
    MemorySearchRequest,
    Principal,
)
from engineering_intelligence.okf.models import (
    OKFBundlePayload,
    OKFExportRequest,
    OKFExportResult,
    OKFImportRequest,
    OKFImportResult,
    OKFValidationReport,
)
from engineering_intelligence.graph.service import GraphService
from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
from engineering_intelligence.persistence.interfaces import MemoryRepository


class EngineeringIntelligenceAdapter(Protocol):
    def build_context(self, request: ContextRequest) -> ContextManifest: ...
    def build_brief(self, request: EngineeringBriefRequest) -> EngineeringBrief: ...
    def search_memory(self, request: MemorySearchRequest) -> list[MemorySearchItem]: ...
    def graph_report(self, request: GraphReportRequest) -> GraphReport: ...
    def graph_explain(self, request: GraphExplainRequest) -> GraphExplainResponse: ...
    def graph_path(self, request: GraphPathRequest) -> GraphPathResponse: ...
    def graph_query(self, request: GraphQueryRequest) -> GraphQueryResponse: ...
    def okf_validate(self, bundle: OKFBundlePayload) -> OKFValidationReport: ...
    def okf_import(self, request: OKFImportRequest) -> OKFImportResult: ...
    def okf_export(self, request: OKFExportRequest) -> OKFExportResult: ...


class LocalAdapter:
    """In-process adapter for agents running inside the trusted platform runtime."""

    def __init__(
        self,
        *,
        engine: ContextEngine,
        brief_builder: EngineeringBriefBuilder,
        memory_store: MemoryRepository,
        principal: Principal,
        graph_service: GraphService | None = None,
    ):
        self.engine = engine
        self.brief_builder = brief_builder
        self.memory_store = memory_store
        self.principal = principal
        self.graph_service = graph_service or GraphService(memory_store)

    def build_context(self, request: ContextRequest) -> ContextManifest:
        return self.engine.build(request, self.principal)

    def build_brief(self, request: EngineeringBriefRequest) -> EngineeringBrief:
        return self.brief_builder.build(request, self.principal)

    def search_memory(self, request: MemorySearchRequest) -> list[MemorySearchItem]:
        matches = self.memory_store.search_memories(
            request.query,
            self.principal,
            repository=request.repository,
            resource_ids=request.resource_ids,
            memory_types=request.memory_types,
            statuses=request.statuses,
            limit=request.limit,
        )
        return [
            MemorySearchItem(memory=memory, score=round(score, 5), retrieval_reason=reasons)
            for memory, score, reasons in matches
        ]

    def graph_report(self, request: GraphReportRequest) -> GraphReport:
        return self.graph_service.report(request, self.principal)

    def graph_explain(self, request: GraphExplainRequest) -> GraphExplainResponse:
        return self.graph_service.explain(request, self.principal)

    def graph_path(self, request: GraphPathRequest) -> GraphPathResponse:
        return self.graph_service.path(request, self.principal)

    def graph_query(self, request: GraphQueryRequest) -> GraphQueryResponse:
        return self.graph_service.query(request, self.principal)

    def okf_validate(self, bundle: OKFBundlePayload) -> OKFValidationReport:
        from engineering_intelligence.okf.service import OKFService
        return OKFService(self.memory_store, self.engine.settings).validate(bundle)

    def okf_import(self, request: OKFImportRequest) -> OKFImportResult:
        from engineering_intelligence.okf.service import OKFService
        return OKFService(self.memory_store, self.engine.settings).import_bundle(request, self.principal)

    def okf_export(self, request: OKFExportRequest) -> OKFExportResult:
        from engineering_intelligence.okf.service import OKFService
        return OKFService(self.memory_store, self.engine.settings).export_memories(request, self.principal)


class HttpAdapter:
    """Remote adapter for IDEs, CI jobs and independently deployed agents."""

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ):
        self._owns_client = client is None
        self._headers = {"Authorization": f"Bearer {token}"}
        self.client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=self._headers,
            timeout=timeout,
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def build_context(self, request: ContextRequest) -> ContextManifest:
        response = self.client.post("/v1/context/build", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return ContextManifest.model_validate(response.json())

    def build_brief(self, request: EngineeringBriefRequest) -> EngineeringBrief:
        response = self.client.post("/v1/memory/brief", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return EngineeringBrief.model_validate(response.json())

    def search_memory(self, request: MemorySearchRequest) -> list[MemorySearchItem]:
        response = self.client.post("/v1/memory/search", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return [MemorySearchItem.model_validate(item) for item in response.json()]

    def graph_report(self, request: GraphReportRequest) -> GraphReport:
        response = self.client.post("/v1/graph/report", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return GraphReport.model_validate(response.json())

    def graph_explain(self, request: GraphExplainRequest) -> GraphExplainResponse:
        response = self.client.post("/v1/graph/explain", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return GraphExplainResponse.model_validate(response.json())

    def graph_path(self, request: GraphPathRequest) -> GraphPathResponse:
        response = self.client.post("/v1/graph/path", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return GraphPathResponse.model_validate(response.json())

    def graph_query(self, request: GraphQueryRequest) -> GraphQueryResponse:
        response = self.client.post("/v1/graph/query", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return GraphQueryResponse.model_validate(response.json())

    def okf_validate(self, bundle: OKFBundlePayload) -> OKFValidationReport:
        response = self.client.post("/v1/okf/validate", json=bundle.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return OKFValidationReport.model_validate(response.json())

    def okf_import(self, request: OKFImportRequest) -> OKFImportResult:
        response = self.client.post("/v1/okf/import", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return OKFImportResult.model_validate(response.json())

    def okf_export(self, request: OKFExportRequest) -> OKFExportResult:
        response = self.client.post("/v1/okf/export", json=request.model_dump(mode="json"), headers=self._headers)
        response.raise_for_status()
        return OKFExportResult.model_validate(response.json())


class EngineeringIntelligenceClient:
    """Stable SDK interface shared by local and remote agents."""

    def __init__(self, adapter: EngineeringIntelligenceAdapter):
        self._adapter = adapter

    def context(self, request: ContextRequest | dict) -> ContextManifest:
        return self._adapter.build_context(ContextRequest.model_validate(request))

    def brief(self, request: EngineeringBriefRequest | dict) -> EngineeringBrief:
        return self._adapter.build_brief(EngineeringBriefRequest.model_validate(request))

    def memories(self, request: MemorySearchRequest | dict) -> list[MemorySearchItem]:
        return self._adapter.search_memory(MemorySearchRequest.model_validate(request))

    def graph_report(self, request: GraphReportRequest | dict) -> GraphReport:
        return self._adapter.graph_report(GraphReportRequest.model_validate(request))

    def graph_explain(self, request: GraphExplainRequest | dict) -> GraphExplainResponse:
        return self._adapter.graph_explain(GraphExplainRequest.model_validate(request))

    def graph_path(self, request: GraphPathRequest | dict) -> GraphPathResponse:
        return self._adapter.graph_path(GraphPathRequest.model_validate(request))

    def graph_query(self, request: GraphQueryRequest | dict) -> GraphQueryResponse:
        return self._adapter.graph_query(GraphQueryRequest.model_validate(request))

    def okf_validate(self, bundle: OKFBundlePayload | dict) -> OKFValidationReport:
        return self._adapter.okf_validate(OKFBundlePayload.model_validate(bundle))

    def okf_import(self, request: OKFImportRequest | dict) -> OKFImportResult:
        return self._adapter.okf_import(OKFImportRequest.model_validate(request))

    def okf_export(self, request: OKFExportRequest | dict) -> OKFExportResult:
        return self._adapter.okf_export(OKFExportRequest.model_validate(request))

