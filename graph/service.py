from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timezone

import networkx as nx

from engineering_intelligence.domain.models import (
    Document,
    EdgeIn,
    GraphCommunity,
    GraphEdgeView,
    GraphExplainRequest,
    GraphExplainResponse,
    GraphNodeSummary,
    GraphPathRequest,
    GraphPathResponse,
    GraphQueryRequest,
    GraphQueryResponse,
    GraphReport,
    GraphReportRequest,
    GraphSurprise,
    Principal,
)
from engineering_intelligence.persistence.interfaces import DocumentRepository

_RELATION_WEIGHT = {
    "CALLS": 1.0,
    "IMPORTS": 0.9,
    "DEFINES": 0.75,
    "IMPLEMENTS": 1.0,
    "EXTENDS": 1.0,
    "RATIONALE_FOR": 0.85,
    "CONTAINS": 0.35,
    "REFERENCES": 0.55,
}


class GraphService:
    """Permission-aware structural graph queries for engineers and agents."""

    def __init__(self, store: DocumentRepository):
        self.store = store

    @staticmethod
    def _repository_match(document: Document, repository: str | None) -> bool:
        if not repository:
            return True
        prefix = f"repo:{repository}"
        return document.resource_id == prefix or document.resource_id.startswith(prefix + ":")

    def _snapshot(
        self, principal: Principal, repository: str | None = None
    ) -> tuple[dict[str, Document], list[EdgeIn]]:
        documents, edges = self.store.graph_snapshot(principal)
        selected = {
            document.id: document
            for document in documents
            if self._repository_match(document, repository)
        }
        selected_ids = set(selected)
        return selected, [
            edge for edge in edges
            if edge.from_id in selected_ids and edge.to_id in selected_ids
        ]

    @staticmethod
    def _graphs(
        documents: dict[str, Document], edges: list[EdgeIn]
    ) -> tuple[nx.MultiDiGraph, nx.Graph]:
        directed = nx.MultiDiGraph()
        undirected = nx.Graph()
        for document_id, document in documents.items():
            attrs = {
                "resource_id": document.resource_id,
                "title": document.title,
                "source": document.source,
            }
            directed.add_node(document_id, **attrs)
            undirected.add_node(document_id, **attrs)
        for edge in edges:
            relation_weight = _RELATION_WEIGHT.get(edge.relation.upper(), 0.65)
            weight = max(0.01, edge.confidence * relation_weight)
            directed.add_edge(
                edge.from_id,
                edge.to_id,
                key=edge.relation,
                weight=weight,
                edge=edge,
            )
            if undirected.has_edge(edge.from_id, edge.to_id):
                undirected[edge.from_id][edge.to_id]["weight"] += weight
            else:
                undirected.add_edge(edge.from_id, edge.to_id, weight=weight)
        return directed, undirected

    @staticmethod
    def _communities(graph: nx.Graph) -> tuple[list[set[str]], dict[str, int]]:
        if graph.number_of_nodes() == 0:
            return [], {}
        if graph.number_of_edges() == 0:
            communities = [{node} for node in graph.nodes]
        else:
            try:
                communities = list(
                    nx.community.louvain_communities(graph, weight="weight", seed=42)
                )
            except (AttributeError, nx.NetworkXError):
                communities = [set(value) for value in nx.community.greedy_modularity_communities(graph)]
        communities = sorted(communities, key=lambda value: (-len(value), sorted(value)[0]))
        membership = {
            node: community_id
            for community_id, community in enumerate(communities, start=1)
            for node in community
        }
        return communities, membership

    @staticmethod
    def _centrality(graph: nx.Graph) -> dict[str, float]:
        if graph.number_of_nodes() <= 1:
            return {node: 0.0 for node in graph.nodes}
        return nx.degree_centrality(graph)

    @staticmethod
    def _node(
        document: Document,
        graph: nx.Graph,
        centrality: dict[str, float],
        membership: dict[str, int],
    ) -> GraphNodeSummary:
        return GraphNodeSummary(
            document_id=document.id,
            resource_id=document.resource_id,
            title=document.title,
            source=document.source,
            classification=document.classification,
            tags=sorted(document.tags),
            degree=int(graph.degree(document.id)) if document.id in graph else 0,
            centrality=round(centrality.get(document.id, 0.0), 6),
            community_id=membership.get(document.id),
        )

    @staticmethod
    def _edge(edge: EdgeIn, documents: dict[str, Document]) -> GraphEdgeView:
        return GraphEdgeView(
            from_resource_id=documents[edge.from_id].resource_id,
            relation=edge.relation,
            to_resource_id=documents[edge.to_id].resource_id,
            provenance=edge.provenance,
            confidence=edge.confidence,
            source_resource_id=edge.source_resource_id,
            source_path=edge.source_path,
            source_line=edge.source_line,
            rationale=edge.rationale,
        )

    def report(
        self, request: GraphReportRequest, principal: Principal
    ) -> GraphReport:
        documents, edges = self._snapshot(principal, request.repository)
        _directed, graph = self._graphs(documents, edges)
        communities, membership = self._communities(graph)
        centrality = self._centrality(graph)
        ranked_nodes = sorted(
            documents.values(),
            key=lambda document: (
                centrality.get(document.id, 0.0),
                graph.degree(document.id) if document.id in graph else 0,
                document.title,
            ),
            reverse=True,
        )
        relation_counts = Counter(edge.relation for edge in edges)
        extraction_mix = Counter(edge.provenance.value for edge in edges)

        community_models: list[GraphCommunity] = []
        for community_id, community in enumerate(
            communities[: request.max_communities], start=1
        ):
            community_edges = [
                edge for edge in edges
                if edge.from_id in community and edge.to_id in community
            ]
            top = sorted(
                community,
                key=lambda node: (
                    centrality.get(node, 0.0),
                    graph.degree(node) if node in graph else 0,
                ),
                reverse=True,
            )[: request.max_nodes_per_community]
            community_models.append(
                GraphCommunity(
                    community_id=community_id,
                    size=len(community),
                    top_nodes=[
                        self._node(documents[node], graph, centrality, membership)
                        for node in top
                    ],
                    relation_counts=dict(Counter(edge.relation for edge in community_edges)),
                )
            )

        surprises: list[GraphSurprise] = []
        for edge in edges:
            from_community = membership.get(edge.from_id)
            to_community = membership.get(edge.to_id)
            if from_community == to_community:
                continue
            rarity = 1.0 / max(1, relation_counts[edge.relation])
            structural = (
                centrality.get(edge.from_id, 0.0) + centrality.get(edge.to_id, 0.0)
            ) / 2
            provenance_factor = {
                "EXTRACTED": 1.0,
                "INFERRED": 0.8,
                "AMBIGUOUS": 0.35,
            }[edge.provenance.value]
            score = edge.confidence * provenance_factor * (1.0 + structural + rarity)
            surprises.append(
                GraphSurprise(
                    edge=self._edge(edge, documents),
                    score=round(score, 6),
                    reason=(
                        f"Connects community {from_community} to {to_community}; "
                        f"relation {edge.relation} occurs {relation_counts[edge.relation]} time(s)"
                    ),
                )
            )
        surprises.sort(key=lambda item: item.score, reverse=True)
        warnings: list[str] = []
        ambiguous = extraction_mix.get("AMBIGUOUS", 0)
        if ambiguous:
            warnings.append(f"{ambiguous} ambiguous edges require verification before use")
        return GraphReport(
            generated_at=datetime.now(timezone.utc),
            principal_id=principal.user_id,
            repository=request.repository,
            node_count=len(documents),
            edge_count=len(edges),
            community_count=len(communities),
            extraction_mix=dict(extraction_mix),
            god_nodes=[
                self._node(document, graph, centrality, membership)
                for document in ranked_nodes[:10]
            ],
            communities=community_models,
            surprising_connections=surprises[: request.max_surprises],
            warnings=warnings,
        )

    def explain(
        self, request: GraphExplainRequest, principal: Principal
    ) -> GraphExplainResponse:
        documents, edges = self._snapshot(principal)
        by_resource = {document.resource_id: document for document in documents.values()}
        document = by_resource.get(request.resource_id)
        if document is None:
            raise KeyError(request.resource_id)
        _directed, graph = self._graphs(documents, edges)
        _communities, membership = self._communities(graph)
        centrality = self._centrality(graph)
        touching = [
            edge for edge in edges
            if edge.from_id == document.id or edge.to_id == document.id
        ]
        touching.sort(key=lambda edge: (edge.confidence, edge.relation), reverse=True)
        neighbours: list[Document] = []
        seen: set[str] = set()
        for edge in touching:
            neighbour_id = edge.to_id if edge.from_id == document.id else edge.from_id
            if neighbour_id in seen:
                continue
            seen.add(neighbour_id)
            neighbours.append(documents[neighbour_id])
            if len(neighbours) >= request.max_neighbours:
                break
        rationale = sorted(
            {
                edge.rationale for edge in touching if edge.rationale
            }
            | {
                documents[edge.from_id].content
                for edge in touching
                if edge.relation == "RATIONALE_FOR" and edge.to_id == document.id
            }
        )
        return GraphExplainResponse(
            node=self._node(document, graph, centrality, membership),
            neighbours=[
                self._node(item, graph, centrality, membership) for item in neighbours
            ],
            edges=[self._edge(edge, documents) for edge in touching[: request.max_neighbours * 2]],
            rationale=rationale[:20],
            warnings=[] if touching else ["This node has no authorised graph relationships"],
        )

    def path(
        self, request: GraphPathRequest, principal: Principal
    ) -> GraphPathResponse:
        documents, edges = self._snapshot(principal)
        by_resource = {document.resource_id: document for document in documents.values()}
        start = by_resource.get(request.from_resource_id)
        end = by_resource.get(request.to_resource_id)
        if start is None or end is None:
            missing = [
                value for value, document in (
                    (request.from_resource_id, start),
                    (request.to_resource_id, end),
                ) if document is None
            ]
            return GraphPathResponse(found=False, warnings=[f"Unknown or unauthorised node(s): {', '.join(missing)}"])
        _directed, graph = self._graphs(documents, edges)
        for left, right, data in graph.edges(data=True):
            data["distance"] = 1.0 / max(0.01, float(data.get("weight", 0.01)))
        try:
            node_ids = nx.shortest_path(
                graph, start.id, end.id, weight="distance", method="dijkstra"
            )
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return GraphPathResponse(found=False, warnings=["No authorised path exists between the nodes"])
        if len(node_ids) - 1 > request.max_hops:
            return GraphPathResponse(
                found=False,
                warnings=[f"Shortest path exceeds the {request.max_hops}-hop limit"],
            )
        _communities, membership = self._communities(graph)
        centrality = self._centrality(graph)
        path_edges: list[EdgeIn] = []
        for left, right in zip(node_ids, node_ids[1:]):
            candidates = [
                edge for edge in edges
                if {edge.from_id, edge.to_id} == {left, right}
            ]
            path_edges.append(max(candidates, key=lambda edge: edge.confidence))
        return GraphPathResponse(
            found=True,
            nodes=[
                self._node(documents[node], graph, centrality, membership)
                for node in node_ids
            ],
            edges=[self._edge(edge, documents) for edge in path_edges],
            total_hops=len(path_edges),
        )

    def query(
        self, request: GraphQueryRequest, principal: Principal
    ) -> GraphQueryResponse:
        documents, edges = self._snapshot(principal, request.repository)
        _directed, graph = self._graphs(documents, edges)
        seed_pairs = [
            pair for pair in self.store.search(request.query, principal, limit=10)
            if pair[0].id in documents
        ]
        seeds = [document for document, _score in seed_pairs]
        communities, membership = self._communities(graph)
        centrality = self._centrality(graph)
        queue = deque((document.id, 0) for document in seeds)
        visited: set[str] = set()
        selected_ids: list[str] = []
        estimated = 0
        while queue and len(selected_ids) < request.max_nodes:
            node_id, depth = queue.popleft()
            if node_id in visited:
                continue
            visited.add(node_id)
            document = documents[node_id]
            cost = max(20, (len(document.title) + min(len(document.content), 800)) // 4)
            if selected_ids and estimated + cost > request.token_budget:
                continue
            selected_ids.append(node_id)
            estimated += cost
            if depth >= request.max_depth:
                continue
            neighbours = sorted(
                graph.neighbors(node_id),
                key=lambda value: graph[node_id][value].get("weight", 0.0),
                reverse=True,
            )
            queue.extend((neighbour, depth + 1) for neighbour in neighbours)
        selected = set(selected_ids)
        selected_edges = [
            edge for edge in edges
            if edge.from_id in selected and edge.to_id in selected
        ]
        return GraphQueryResponse(
            query=request.query,
            seeds=[
                self._node(document, graph, centrality, membership) for document in seeds
            ],
            nodes=[
                self._node(documents[node], graph, centrality, membership)
                for node in selected_ids
            ],
            edges=[self._edge(edge, documents) for edge in selected_edges],
            estimated_tokens=estimated,
            warnings=[] if selected_ids else ["No authorised graph seeds matched the query"],
        )
