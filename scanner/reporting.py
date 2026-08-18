from __future__ import annotations

from collections import Counter, defaultdict, deque
from pathlib import Path

_PROVENANCE_WEIGHT = {"EXTRACTED": 1.0, "INFERRED": 0.72, "AMBIGUOUS": 0.35}
_COMMUNITY_RELATIONS = {"CALLS", "IMPORTS", "IMPLEMENTS", "EXTENDS", "REFERENCES"}


def _snapshot_graph(snapshot: dict) -> tuple[dict[str, dict], list[dict], dict[str, dict[str, float]]]:
    chunks = {
        str(item["resource_id"]): item
        for item in snapshot.get("chunks", [])
        if item.get("resource_id")
    }
    edges = [
        edge
        for edge in snapshot.get("edges", [])
        if edge.get("from_resource_id") in chunks and edge.get("to_resource_id") in chunks
    ]
    adjacency: dict[str, dict[str, float]] = defaultdict(dict)
    for edge in edges:
        provenance = str(edge.get("provenance", "EXTRACTED")).upper()
        confidence = float(edge.get("confidence", 1.0))
        weight = max(0.01, confidence * _PROVENANCE_WEIGHT.get(provenance, 0.5))
        left = str(edge["from_resource_id"])
        right = str(edge["to_resource_id"])
        adjacency[left][right] = adjacency[left].get(right, 0.0) + weight
        adjacency[right][left] = adjacency[right].get(left, 0.0) + weight
    for node in chunks:
        adjacency.setdefault(node, {})
    return chunks, edges, dict(adjacency)


def _structural_communities(chunks: dict[str, dict], edges: list[dict]) -> list[set[str]]:
    """Find deterministic local clusters without external graph dependencies."""

    adjacency: dict[str, set[str]] = {node: set() for node in chunks}
    for edge in edges:
        relation = str(edge.get("relation", "")).upper()
        if relation not in _COMMUNITY_RELATIONS:
            continue
        left = str(edge["from_resource_id"])
        right = str(edge["to_resource_id"])
        adjacency[left].add(right)
        adjacency[right].add(left)

    communities: list[set[str]] = []
    remaining = set(chunks)
    while remaining:
        start = min(remaining)
        queue = deque([start])
        community: set[str] = set()
        while queue:
            node = queue.popleft()
            if node in community:
                continue
            community.add(node)
            queue.extend(sorted(adjacency[node] - community))
        remaining -= community
        communities.append(community)
    return sorted(communities, key=lambda value: (-len(value), min(value)))


def render_snapshot_report(snapshot: dict, *, max_nodes: int = 12, max_communities: int = 8) -> str:
    """Create a compact local report without exposing raw source content."""

    chunks, edges, adjacency = _snapshot_graph(snapshot)
    denominator = max(1, len(chunks) - 1)
    centrality = {node: len(neighbours) / denominator for node, neighbours in adjacency.items()}
    ranked = sorted(
        chunks,
        key=lambda node: (-centrality.get(node, 0.0), str(chunks[node].get("title", node))),
    )[:max_nodes]
    communities = _structural_communities(chunks, edges)[:max_communities]
    membership = {
        node: community_id
        for community_id, community in enumerate(communities, start=1)
        for node in community
    }
    provenance = Counter(str(edge.get("provenance", "EXTRACTED")).upper() for edge in edges)
    relations = Counter(str(edge.get("relation", "RELATED_TO")).upper() for edge in edges)
    cross = [
        edge
        for edge in edges
        if membership.get(str(edge.get("from_resource_id")))
        and membership.get(str(edge.get("to_resource_id")))
        and membership[str(edge["from_resource_id"])] != membership[str(edge["to_resource_id"])]
    ]
    cross.sort(
        key=lambda edge: (
            -float(edge.get("confidence", 1.0)),
            str(edge.get("relation", "")),
        )
    )

    repository = snapshot.get("repository", {})
    lines = [
        "# Engineering Graph Report",
        "",
        f"**Repository:** `{repository.get('repository_id', 'unknown')}`  ",
        f"**Revision:** `{repository.get('commit', 'unknown')}`  ",
        f"**Nodes:** {len(chunks)}  ",
        f"**Edges:** {len(edges)}  ",
        f"**Structural communities:** {len(communities)}",
        "",
        "> Start here before broad file search. Use the graph to identify likely modules, then inspect source evidence. Treat inferred and ambiguous edges as hypotheses, not facts.",
        "",
        "## Evidence quality",
        "",
        "| Provenance | Edges | Meaning |",
        "|---|---:|---|",
        f"| Extracted | {provenance.get('EXTRACTED', 0)} | Deterministically observed in source or metadata |",
        f"| Inferred | {provenance.get('INFERRED', 0)} | Strong repository-level relationship requiring verification |",
        f"| Ambiguous | {provenance.get('AMBIGUOUS', 0)} | Multiple plausible targets or weak evidence |",
        "",
        "## Central engineering resources",
        "",
    ]
    if ranked:
        lines.extend(
            f"- **{chunks[node].get('title', node)}**  "
            f"`{node}`  centrality `{centrality.get(node, 0.0):.3f}`"
            for node in ranked
        )
    else:
        lines.append("- No graph nodes were extracted.")

    lines.extend(["", "## Structural communities", ""])
    for community_id, community in enumerate(communities, start=1):
        top = sorted(
            community,
            key=lambda node: (-centrality.get(node, 0.0), str(chunks[node].get("title", node))),
        )[:6]
        lines.append(f"### Community {community_id} · {len(community)} resources")
        lines.extend(f"- {chunks[node].get('title', node)} (`{node}`)" for node in top)
        lines.append("")

    lines.extend(["## Dominant relationships", ""])
    if relations:
        lines.extend(f"- `{relation}`: {count}" for relation, count in relations.most_common(12))
    else:
        lines.append("- No relationships were extracted.")

    lines.extend(["", "## Cross-community connections", ""])
    if cross:
        for edge in cross[:12]:
            lines.append(
                f"- `{edge.get('from_resource_id')}` **{edge.get('relation')}** "
                f"`{edge.get('to_resource_id')}` · {edge.get('provenance', 'EXTRACTED')} "
                f"· confidence {float(edge.get('confidence', 1.0)):.2f}"
            )
    else:
        lines.append("- No cross-community links were identified in this snapshot.")

    lines.extend(
        [
            "",
            "## Suggested agent workflow",
            "",
            "1. Read this report before broad glob or grep operations.",
            "2. Start with central resources and the relevant community.",
            "3. Use `graph.explain` for one resource and `graph.path` for relationship evidence.",
            "4. Verify inferred or ambiguous relationships against source before changing code.",
            "5. Use the Context Engine to assemble permission-aware Generation or Verification Context.",
            "",
        ]
    )
    return "\n".join(lines)


def write_snapshot_report(snapshot: dict, output: str | Path) -> Path:
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_snapshot_report(snapshot), encoding="utf-8")
    return path


_AGENT_SECTION_START = "<!-- engineering-intelligence:start -->"
_AGENT_SECTION_END = "<!-- engineering-intelligence:end -->"
_AGENT_TEXT = f"""{_AGENT_SECTION_START}
## Engineering intelligence workflow

Before broad file discovery or repository-wide grep:

1. Read `.engineering-intelligence/GRAPH_REPORT.md` when present.
2. Use graph communities and central resources to narrow the search area.
3. Use `graph.explain`, `graph.path`, or `graph.query` through the platform SDK or skills API.
4. Treat `EXTRACTED` edges as observed evidence, `INFERRED` edges as hypotheses to verify, and `AMBIGUOUS` edges as unresolved.
5. Do not bypass repository permissions, policy filters, or source provenance.
6. Request Generation Context before implementation and Verification Context before review.
{_AGENT_SECTION_END}
"""


def install_agent_instructions(repository: str | Path, target: str = "agents") -> Path:
    root = Path(repository).resolve()
    filename = "CLAUDE.md" if target.lower() == "claude" else "AGENTS.md"
    path = root / filename
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if _AGENT_SECTION_START in existing and _AGENT_SECTION_END in existing:
        before, remainder = existing.split(_AGENT_SECTION_START, 1)
        _old, after = remainder.split(_AGENT_SECTION_END, 1)
        content = before.rstrip() + "\n\n" + _AGENT_TEXT + after.lstrip("\n")
    else:
        content = existing.rstrip() + ("\n\n" if existing.strip() else "") + _AGENT_TEXT
    path.write_text(content.rstrip() + "\n", encoding="utf-8")
    return path
