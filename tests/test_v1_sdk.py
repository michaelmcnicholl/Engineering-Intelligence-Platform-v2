import json

import httpx

from engineering_intelligence.config import Settings
from engineering_intelligence.context.engine import ContextEngine
from engineering_intelligence.domain.models import (
    Classification,
    ContextProfile,
    ContextRequest,
    DocumentIn,
    Principal,
)
from engineering_intelligence.memory.briefs import EngineeringBriefBuilder
from engineering_intelligence.persistence.sqlite.store import SQLiteStore
from engineering_intelligence.sdk import EngineeringIntelligenceClient, HttpAdapter, LocalAdapter


def _local_client(tmp_path):
    store = SQLiteStore(str(tmp_path / "sdk.db"))
    settings = Settings(database_path=store.path, audit_hmac_key="sdk-key")
    store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:inventory/api:src/stock.py#reserve",
            title="Reserve stock",
            content="def reserve(): return True",
            classification=Classification.INTERNAL,
            allowed_groups={"inventory"},
            tags={"inventory", "reserve"},
        )
    )
    principal = Principal(
        user_id="developer",
        groups={"inventory"},
        scopes={"context:read", "memory:read"},
    )
    adapter = LocalAdapter(
        engine=ContextEngine(store, settings),
        brief_builder=EngineeringBriefBuilder(store, settings),
        memory_store=store,
        principal=principal,
    )
    return EngineeringIntelligenceClient(adapter)


def test_local_sdk_uses_same_interface_as_remote_sdk(tmp_path):
    client = _local_client(tmp_path)
    manifest = client.context(
        ContextRequest(
            task="Change stock reservation",
            profile=ContextProfile.GENERATION,
            changed_resource_ids=["repo:inventory/api:src/stock.py#reserve"],
        )
    )
    assert manifest.items[0].title == "Reserve stock"
    assert manifest.quality is not None


def test_http_sdk_deserialises_context_manifest(tmp_path):
    local_manifest = _local_client(tmp_path).context(
        {
            "task": "Change stock reservation",
            "profile": "generation",
            "changed_resource_ids": ["repo:inventory/api:src/stock.py#reserve"],
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/context/build"
        assert request.headers["Authorization"] == "Bearer test-token"
        return httpx.Response(200, content=json.dumps(local_manifest.model_dump(mode="json")))

    http_client = httpx.Client(
        base_url="https://context.example",
        transport=httpx.MockTransport(handler),
    )
    client = EngineeringIntelligenceClient(
        HttpAdapter(
            base_url="https://context.example",
            token="test-token",
            client=http_client,
        )
    )
    remote_manifest = client.context(
        {"task": "Change stock reservation", "profile": "generation"}
    )
    assert remote_manifest.context_hash == local_manifest.context_hash


def test_local_sdk_exposes_permission_aware_graph(tmp_path):
    client = _local_client(tmp_path)
    report = client.graph_report({"repository": "inventory/api"})
    assert report.node_count == 1
    assert report.edge_count == 0


def test_http_sdk_deserialises_graph_report(tmp_path):
    local_report = _local_client(tmp_path).graph_report({"repository": "inventory/api"})

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/graph/report"
        assert request.headers["Authorization"] == "Bearer test-token"
        return httpx.Response(200, content=json.dumps(local_report.model_dump(mode="json")))

    http_client = httpx.Client(
        base_url="https://context.example",
        transport=httpx.MockTransport(handler),
    )
    client = EngineeringIntelligenceClient(
        HttpAdapter(
            base_url="https://context.example",
            token="test-token",
            client=http_client,
        )
    )
    remote_report = client.graph_report({"repository": "inventory/api"})
    assert remote_report.node_count == local_report.node_count
