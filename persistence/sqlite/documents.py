from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from collections import deque
from collections.abc import Iterable
from datetime import datetime, timezone
from uuid import uuid4

from engineering_intelligence.domain.models import (
    Classification,
    Document,
    DocumentIn,
    EdgeIn,
    EdgeProvenance,
    Principal,
)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:#-]{1,}")

def _terms(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text)}

class DocumentRepositoryMixin:
    def upsert_document(self, payload: DocumentIn, snapshot_id: str = "") -> Document:
            content_hash = hashlib.sha256(payload.content.encode()).hexdigest()
            now = datetime.now(timezone.utc)
            with self._lock, self._connect() as db:
                row = db.execute(
                    "SELECT id, created_at FROM documents WHERE source=? AND resource_id=? AND revision=?",
                    (payload.source, payload.resource_id, payload.revision),
                ).fetchone()
                doc_id = row["id"] if row else str(uuid4())
                created_at = row["created_at"] if row else now.isoformat()
                db.execute(
                    """
                    INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source, resource_id, revision) DO UPDATE SET
                      title=excluded.title, content=excluded.content,
                      classification=excluded.classification,
                      allowed_groups=excluded.allowed_groups, tags=excluded.tags,
                      authoritative=excluded.authoritative, updated_at=excluded.updated_at,
                      content_hash=excluded.content_hash
                    """,
                    (
                        doc_id,
                        payload.source,
                        payload.resource_id,
                        payload.title,
                        payload.content,
                        payload.classification.value,
                        json.dumps(sorted(payload.allowed_groups)),
                        json.dumps(sorted(payload.tags)),
                        payload.revision,
                        int(payload.authoritative),
                        payload.updated_at.isoformat(),
                        created_at,
                        content_hash,
                    ),
                )
                db.execute(
                    """
                    INSERT INTO resource_status(source, resource_id, active, latest_document_id, updated_at, snapshot_id)
                    VALUES (?, ?, 1, ?, ?, ?)
                    ON CONFLICT(source, resource_id) DO UPDATE SET
                        active=1,
                        latest_document_id=excluded.latest_document_id,
                        updated_at=excluded.updated_at,
                        snapshot_id=excluded.snapshot_id
                    """,
                    (
                        payload.source,
                        payload.resource_id,
                        doc_id,
                        payload.updated_at.isoformat(),
                        snapshot_id,
                    ),
                )
            return self.get_document(doc_id)

    def mark_resource_deleted(self, source: str, resource_id: str, snapshot_id: str) -> None:
            with self._connect() as db:
                db.execute(
                    """
                    INSERT INTO resource_status(source, resource_id, active, latest_document_id, updated_at, snapshot_id)
                    VALUES (?, ?, 0, NULL, ?, ?)
                    ON CONFLICT(source, resource_id) DO UPDATE SET
                        active=0, latest_document_id=NULL,
                        updated_at=excluded.updated_at, snapshot_id=excluded.snapshot_id
                    """,
                    (source, resource_id, datetime.now(timezone.utc).isoformat(), snapshot_id),
                )

    def add_edge(self, edge: EdgeIn) -> None:
            with self._connect() as db:
                db.execute(
                    """
                    INSERT INTO edges(
                        from_id, relation, to_id, provenance, confidence,
                        source_resource_id, source_path, source_line, rationale
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(from_id, relation, to_id) DO UPDATE SET
                        provenance=excluded.provenance,
                        confidence=excluded.confidence,
                        source_resource_id=excluded.source_resource_id,
                        source_path=excluded.source_path,
                        source_line=excluded.source_line,
                        rationale=excluded.rationale
                    """,
                    (
                        edge.from_id, edge.relation, edge.to_id, edge.provenance.value,
                        edge.confidence, edge.source_resource_id, edge.source_path,
                        edge.source_line, edge.rationale,
                    ),
                )

    def get_document(self, doc_id: str) -> Document:
            with self._connect() as db:
                row = db.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
            if not row:
                raise KeyError(doc_id)
            return self._row_to_document(row)

    def find_by_resource_ids(self, resource_ids: Iterable[str]) -> list[Document]:
            values = list(dict.fromkeys(resource_ids))
            if not values:
                return []
            marks = ",".join("?" for _ in values)
            with self._connect() as db:
                rows = db.execute(
                    f"""
                    SELECT d.* FROM documents d
                    JOIN resource_status s ON s.latest_document_id=d.id
                    WHERE s.active=1 AND d.resource_id IN ({marks})
                    """,
                    values,
                ).fetchall()
            return [self._row_to_document(row) for row in rows]

    def accessible(self, principal: Principal) -> list[Document]:
            with self._connect() as db:
                rows = db.execute(
                    """
                    SELECT d.* FROM documents d
                    JOIN resource_status s ON s.latest_document_id=d.id
                    WHERE s.active=1
                    """
                ).fetchall()
            docs = [self._row_to_document(row) for row in rows]
            return [doc for doc in docs if self._is_accessible(doc, principal)]

    @staticmethod
    def _is_accessible(doc: Document, principal: Principal) -> bool:
            if doc.classification == Classification.PROHIBITED:
                return False
            return not doc.allowed_groups or bool(doc.allowed_groups.intersection(principal.groups))

    def graph_snapshot(self, principal: Principal) -> tuple[list[Document], list[EdgeIn]]:
            documents = self.accessible(principal)
            accessible_ids = {document.id for document in documents}
            if not accessible_ids:
                return documents, []
            with self._connect() as db:
                rows = db.execute(
                    """
                    SELECT from_id, relation, to_id, provenance, confidence,
                           source_resource_id, source_path, source_line, rationale
                    FROM edges
                    """
                ).fetchall()
            edges: list[EdgeIn] = []
            for row in rows:
                if row["from_id"] not in accessible_ids or row["to_id"] not in accessible_ids:
                    continue
                provenance = row["provenance"] or "EXTRACTED"
                try:
                    score = float(row["confidence"])
                except (TypeError, ValueError):
                    legacy = str(row["confidence"] or "STATIC")
                    score = {
                        "DECLARED": 1.0, "STATIC": 1.0, "OBSERVED": 0.98,
                        "CURATED": 1.0, "INFERRED": 0.8, "AMBIGUOUS": 0.45,
                    }.get(legacy.upper(), 0.5)
                    provenance = {
                        "INFERRED": "INFERRED", "AMBIGUOUS": "AMBIGUOUS",
                    }.get(legacy.upper(), "EXTRACTED")
                edges.append(
                    EdgeIn(
                        from_id=row["from_id"], relation=row["relation"], to_id=row["to_id"],
                        provenance=EdgeProvenance(provenance), confidence=score,
                        source_resource_id=row["source_resource_id"] or "",
                        source_path=row["source_path"] or "",
                        source_line=row["source_line"], rationale=row["rationale"] or "",
                    )
                )
            return documents, edges

    def search(self, query: str, principal: Principal, limit: int = 30) -> list[tuple[Document, float]]:
            query_terms = _terms(query)
            scored: list[tuple[Document, float]] = []
            for doc in self.accessible(principal):
                title_terms = _terms(doc.title)
                body_terms = _terms(doc.content)
                tag_terms = {tag.lower() for tag in doc.tags}
                overlap = len(query_terms.intersection(body_terms))
                title_overlap = len(query_terms.intersection(title_terms))
                tag_overlap = len(query_terms.intersection(tag_terms))
                denominator = math.sqrt(max(1, len(query_terms)) * max(1, len(body_terms)))
                score = overlap / denominator + title_overlap * 0.25 + tag_overlap * 0.35
                if doc.authoritative:
                    score += 0.05
                if score > 0:
                    scored.append((doc, score))
            scored.sort(key=lambda pair: pair[1], reverse=True)
            return scored[:limit]

    def graph_expand(
            self, seed_ids: Iterable[str], principal: Principal, depth: int
        ) -> list[tuple[Document, int, str]]:
            accessible = {doc.id: doc for doc in self.accessible(principal)}
            queue = deque((seed, 0) for seed in seed_ids if seed in accessible)
            seen = {seed for seed, _ in queue}
            output: list[tuple[Document, int, str]] = []
            with self._connect() as db:
                while queue:
                    node, distance = queue.popleft()
                    if distance >= depth:
                        continue
                    rows = db.execute(
                        "SELECT from_id, relation, to_id FROM edges WHERE from_id=? OR to_id=?",
                        (node, node),
                    ).fetchall()
                    for row in rows:
                        neighbour = row["to_id"] if row["from_id"] == node else row["from_id"]
                        if neighbour not in accessible or neighbour in seen:
                            continue
                        seen.add(neighbour)
                        output.append((accessible[neighbour], distance + 1, row["relation"]))
                        queue.append((neighbour, distance + 1))
            return output

    @staticmethod
    def _row_to_document(row: sqlite3.Row) -> Document:
            return Document(
                id=row["id"],
                source=row["source"],
                resource_id=row["resource_id"],
                title=row["title"],
                content=row["content"],
                classification=Classification(row["classification"]),
                allowed_groups=set(json.loads(row["allowed_groups"])),
                tags=set(json.loads(row["tags"])),
                revision=row["revision"],
                authoritative=bool(row["authoritative"]),
                updated_at=datetime.fromisoformat(row["updated_at"]),
                created_at=datetime.fromisoformat(row["created_at"]),
                content_hash=row["content_hash"],
            )
