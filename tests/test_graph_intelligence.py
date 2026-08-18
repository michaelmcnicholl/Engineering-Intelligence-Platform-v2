from pathlib import Path

from engineering_intelligence.domain.models import (
    Classification,
    DocumentIn,
    EdgeIn,
    EdgeProvenance,
    GraphExplainRequest,
    GraphPathRequest,
    GraphQueryRequest,
    GraphReportRequest,
    Principal,
)
from engineering_intelligence.graph.reporting import (
    install_agent_instructions,
    render_snapshot_report,
)
from engineering_intelligence.graph.service import GraphService
from engineering_intelligence.persistence.sqlite.store import SQLiteStore
from engineering_intelligence.scanner.extractors import extract


def _graph_store(tmp_path: Path):
    store = SQLiteStore(str(tmp_path / "graph.db"))
    group = {"orders"}
    repository = store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api",
            title="Orders API",
            content="Order processing repository",
            classification=Classification.INTERNAL,
            allowed_groups=group,
            tags={"orders", "repository"},
        )
    )
    process = store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api:src/order.py#process_order",
            title="Process order",
            content="Coordinates order processing and retry policy",
            classification=Classification.INTERNAL,
            allowed_groups=group,
            tags={"orders", "processing"},
        )
    )
    retry = store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api:src/retry.py#retry_policy",
            title="Retry policy",
            content="Idempotent retry strategy",
            classification=Classification.INTERNAL,
            allowed_groups=group,
            tags={"retry", "idempotent"},
        )
    )
    rationale = store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api:docs/adr/0001.md#rationale",
            title="Retry rationale",
            content="Retries remain outside the transaction to avoid lock amplification.",
            classification=Classification.INTERNAL,
            allowed_groups=group,
            tags={"rationale", "adr"},
        )
    )
    secret = store.upsert_document(
        DocumentIn(
            source="repository",
            resource_id="repo:orders/api:restricted/internal.py#secret",
            title="Restricted implementation",
            content="Restricted content",
            classification=Classification.RESTRICTED,
            allowed_groups={"security"},
        )
    )
    store.add_edge(
        EdgeIn(
            from_id=repository.id,
            relation="CONTAINS",
            to_id=process.id,
            provenance=EdgeProvenance.EXTRACTED,
            confidence=1.0,
            source_path="src/order.py",
        )
    )
    store.add_edge(
        EdgeIn(
            from_id=process.id,
            relation="CALLS",
            to_id=retry.id,
            provenance=EdgeProvenance.INFERRED,
            confidence=0.86,
            source_path="src/order.py",
            source_line=12,
            rationale="Unique repository-level symbol match",
        )
    )
    store.add_edge(
        EdgeIn(
            from_id=rationale.id,
            relation="RATIONALE_FOR",
            to_id=retry.id,
            provenance=EdgeProvenance.EXTRACTED,
            confidence=1.0,
            rationale="Approved architecture decision",
        )
    )
    store.add_edge(
        EdgeIn(
            from_id=retry.id,
            relation="REFERENCES",
            to_id=secret.id,
            provenance=EdgeProvenance.AMBIGUOUS,
            confidence=0.35,
        )
    )
    return store


def test_graph_queries_are_permission_aware_and_auditable(tmp_path):
    store = _graph_store(tmp_path)
    graph = GraphService(store)
    principal = Principal(
        user_id="engineer",
        groups={"orders"},
        scopes={"context:read"},
    )

    report = graph.report(GraphReportRequest(repository="orders/api"), principal)
    assert report.node_count == 4
    assert report.edge_count == 3
    assert report.extraction_mix == {"EXTRACTED": 2, "INFERRED": 1}
    assert all("restricted" not in item.resource_id for item in report.god_nodes)

    explained = graph.explain(
        GraphExplainRequest(resource_id="repo:orders/api:src/retry.py#retry_policy"),
        principal,
    )
    assert explained.node.title == "Retry policy"
    assert "Approved architecture decision" in explained.rationale
    assert any(edge.provenance == EdgeProvenance.INFERRED for edge in explained.edges)

    path = graph.path(
        GraphPathRequest(
            from_resource_id="repo:orders/api",
            to_resource_id="repo:orders/api:src/retry.py#retry_policy",
        ),
        principal,
    )
    assert path.found is True
    assert path.total_hops == 2
    assert [edge.relation for edge in path.edges] == ["CONTAINS", "CALLS"]

    query = graph.query(
        GraphQueryRequest(query="order retry", repository="orders/api", token_budget=500),
        principal,
    )
    assert query.nodes
    assert query.estimated_tokens <= 500
    assert all("restricted" not in node.resource_id for node in query.nodes)


def test_scanner_extracts_rationale_and_edge_provenance():
    code = """# WHY: keep retries outside the transaction

def retry_policy():
    return 3


def process_order():
    \"\"\"Coordinates idempotent order processing.\"\"\"
    return retry_policy()
"""
    chunks, edges = extract("orders/api", "src/order.py", code, 6000)
    assert any(chunk.kind == "rationale" for chunk in chunks)
    calls = [edge for edge in edges if edge.relation == "CALLS"]
    assert len(calls) == 1
    assert calls[0].provenance == "EXTRACTED"
    assert calls[0].rationale == "AST-resolved local call"
    assert any(edge.relation == "RATIONALE_FOR" for edge in edges)


def test_local_graph_report_and_agent_instructions(tmp_path):
    snapshot = {
        "repository": {"repository_id": "orders/api", "commit": "abc123"},
        "chunks": [
            {"resource_id": "repo:orders/api", "title": "Orders API"},
            {
                "resource_id": "repo:orders/api:src/order.py#process_order",
                "title": "Process order",
            },
        ],
        "edges": [
            {
                "from_resource_id": "repo:orders/api",
                "relation": "CONTAINS",
                "to_resource_id": "repo:orders/api:src/order.py#process_order",
                "provenance": "EXTRACTED",
                "confidence": 1.0,
            }
        ],
    }
    report = render_snapshot_report(snapshot)
    assert "# Engineering Graph Report" in report
    assert "Extracted | 1" in report
    assert "graph.explain" in report

    agents = install_agent_instructions(tmp_path, "agents")
    claude = install_agent_instructions(tmp_path, "claude")
    assert agents.name == "AGENTS.md"
    assert claude.name == "CLAUDE.md"
    assert "GRAPH_REPORT.md" in agents.read_text()
    install_agent_instructions(tmp_path, "agents")
    assert agents.read_text().count("engineering-intelligence:start") == 1
