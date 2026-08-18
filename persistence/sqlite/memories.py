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
    MemoryLinkIn,
    MemoryObject,
    MemoryObjectIn,
    MemoryObservation,
    MemoryObservationIn,
    MemoryStatus,
    MemoryType,
    Principal,
)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:#-]{1,}")

def _terms(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text)}

class MemoryRepositoryMixin:
    def record_memory_observation(self, payload: MemoryObservationIn) -> MemoryObservation:
            material = {
                "subject_key": payload.subject_key,
                "memory_type": payload.memory_type.value,
                "statement": payload.statement,
                "detail": payload.detail,
                "source": payload.source,
                "resource_id": payload.resource_id,
                "repository_id": payload.repository_id,
                "authority": payload.authority,
                "evidence_type": payload.evidence_type,
                "relationship": payload.relationship,
            }
            content_hash = hashlib.sha256(
                json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            now = datetime.now(timezone.utc)
            with self._connect() as db:
                row = db.execute(
                    """SELECT id, created_at, status FROM memory_observations
                    WHERE subject_key=? AND source=? AND resource_id=? AND content_hash=?""",
                    (payload.subject_key, payload.source, payload.resource_id, content_hash),
                ).fetchone()
                observation_id = row["id"] if row else str(uuid4())
                created_at = row["created_at"] if row else now.isoformat()
                status = row["status"] if row else "pending"
                db.execute(
                    """
                    INSERT INTO memory_observations VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    ON CONFLICT(subject_key, source, resource_id, content_hash) DO UPDATE SET
                        statement=excluded.statement, detail=excluded.detail, author=excluded.author,
                        authority=excluded.authority, evidence_type=excluded.evidence_type,
                        relationship=excluded.relationship, classification=excluded.classification,
                        allowed_groups=excluded.allowed_groups, observed_at=excluded.observed_at
                    """,
                    (
                        observation_id, payload.subject_key, payload.memory_type.value,
                        payload.statement, payload.detail, payload.source, payload.resource_id,
                        payload.repository_id, payload.author, payload.authority, payload.evidence_type,
                        payload.relationship, payload.classification.value,
                        json.dumps(sorted(payload.allowed_groups)), payload.observed_at.isoformat(),
                        status, content_hash, created_at,
                    ),
                )
            return self.get_memory_observation(observation_id)

    def get_memory_observation(self, observation_id: str) -> MemoryObservation:
            with self._connect() as db:
                row = db.execute(
                    "SELECT * FROM memory_observations WHERE id=?", (observation_id,)
                ).fetchone()
            if not row:
                raise KeyError(observation_id)
            return self._row_to_observation(row)

    def memory_observations(
            self, subject_key: str, status: str | None = "pending"
        ) -> list[MemoryObservation]:
            with self._connect() as db:
                if status:
                    rows = db.execute(
                        """SELECT * FROM memory_observations
                        WHERE subject_key=? AND status=? ORDER BY observed_at""",
                        (subject_key, status),
                    ).fetchall()
                else:
                    rows = db.execute(
                        "SELECT * FROM memory_observations WHERE subject_key=? ORDER BY observed_at",
                        (subject_key,),
                    ).fetchall()
            return [self._row_to_observation(row) for row in rows]

    def mark_observations_promoted(self, observation_ids: Iterable[str]) -> None:
            values = list(observation_ids)
            if not values:
                return
            marks = ",".join("?" for _ in values)
            with self._connect() as db:
                db.execute(
                    f"UPDATE memory_observations SET status='promoted' WHERE id IN ({marks})",
                    values,
                )

    def upsert_memory(self, payload: MemoryObjectIn) -> MemoryObject:
            material = {
                "memory_key": payload.memory_key,
                "memory_type": payload.memory_type.value,
                "title": payload.title,
                "summary": payload.summary,
                "detail": payload.detail,
                "owner": payload.owner,
                "repository_ids": sorted(payload.repository_ids),
                "resource_ids": sorted(payload.resource_ids),
                "business_capabilities": sorted(payload.business_capabilities),
                "source_refs": sorted(payload.source_refs),
                "evidence": [item.model_dump(mode="json") for item in payload.evidence],
                "tags": sorted(payload.tags),
                "classification": payload.classification.value,
                "allowed_groups": sorted(payload.allowed_groups),
                "confidence": payload.confidence,
                "confidence_reason": payload.confidence_reason,
                "status": payload.status.value,
                "valid_from": payload.valid_from.isoformat(),
                "valid_to": payload.valid_to.isoformat() if payload.valid_to else None,
                "revision": payload.revision,
                "supersedes": sorted(payload.supersedes),
            }
            content_hash = hashlib.sha256(
                json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            now = datetime.now(timezone.utc)
            with self._lock, self._connect() as db:
                current_row = db.execute(
                    "SELECT latest_revision_id FROM memory_current WHERE memory_key=?",
                    (payload.memory_key,),
                ).fetchone()
                row = db.execute(
                    "SELECT id, created_at FROM memory_revisions WHERE memory_key=? AND revision=?",
                    (payload.memory_key, payload.revision),
                ).fetchone()
                memory_id = row["id"] if row else str(uuid4())
                created_at = row["created_at"] if row else now.isoformat()
                db.execute(
                    """
                    INSERT INTO memory_revisions VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    ON CONFLICT(memory_key, revision) DO UPDATE SET
                        memory_type=excluded.memory_type, title=excluded.title,
                        summary=excluded.summary, detail=excluded.detail, owner=excluded.owner,
                        repository_ids=excluded.repository_ids, resource_ids=excluded.resource_ids,
                        business_capabilities=excluded.business_capabilities,
                        source_refs=excluded.source_refs, evidence_json=excluded.evidence_json,
                        tags=excluded.tags, classification=excluded.classification,
                        allowed_groups=excluded.allowed_groups, confidence=excluded.confidence,
                        confidence_reason=excluded.confidence_reason, status=excluded.status,
                        valid_from=excluded.valid_from, valid_to=excluded.valid_to,
                        supersedes=excluded.supersedes, updated_at=excluded.updated_at,
                        content_hash=excluded.content_hash
                    """,
                    (
                        memory_id, payload.memory_key, payload.memory_type.value, payload.title,
                        payload.summary, payload.detail, payload.owner,
                        json.dumps(sorted(payload.repository_ids)),
                        json.dumps(sorted(payload.resource_ids)),
                        json.dumps(sorted(payload.business_capabilities)),
                        json.dumps(sorted(payload.source_refs)),
                        json.dumps([item.model_dump(mode="json") for item in payload.evidence], sort_keys=True),
                        json.dumps(sorted(payload.tags)), payload.classification.value,
                        json.dumps(sorted(payload.allowed_groups)), float(payload.confidence or 0.0),
                        payload.confidence_reason, payload.status.value, payload.valid_from.isoformat(),
                        payload.valid_to.isoformat() if payload.valid_to else None, payload.revision,
                        json.dumps(sorted(payload.supersedes)), payload.updated_at.isoformat(),
                        created_at, content_hash,
                    ),
                )
                if current_row and current_row["latest_revision_id"] != memory_id:
                    db.execute(
                        """UPDATE memory_revisions
                        SET status=?, valid_to=COALESCE(valid_to, ?)
                        WHERE id=?""",
                        (
                            MemoryStatus.SUPERSEDED.value,
                            payload.updated_at.isoformat(),
                            current_row["latest_revision_id"],
                        ),
                    )
                db.execute(
                    """
                    INSERT INTO memory_current(memory_key, latest_revision_id, status, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(memory_key) DO UPDATE SET
                        latest_revision_id=excluded.latest_revision_id,
                        status=excluded.status, updated_at=excluded.updated_at
                    """,
                    (payload.memory_key, memory_id, payload.status.value, payload.updated_at.isoformat()),
                )
                for old_key in payload.supersedes:
                    db.execute(
                        "UPDATE memory_current SET status=?, updated_at=? WHERE memory_key=?",
                        (MemoryStatus.SUPERSEDED.value, payload.updated_at.isoformat(), old_key),
                    )
                    db.execute(
                        """UPDATE memory_revisions SET status=?, valid_to=COALESCE(valid_to, ?)
                        WHERE id=(SELECT latest_revision_id FROM memory_current WHERE memory_key=?)""",
                        (
                            MemoryStatus.SUPERSEDED.value,
                            payload.updated_at.isoformat(),
                            old_key,
                        ),
                    )
            return self.get_memory(payload.memory_key)

    def set_memory_status(
            self, memory_key: str, status: MemoryStatus, updated_at: datetime | None = None
        ) -> bool:
            when = (updated_at or datetime.now(timezone.utc)).isoformat()
            with self._connect() as db:
                cursor = db.execute(
                    "UPDATE memory_current SET status=?, updated_at=? WHERE memory_key=?",
                    (status.value, when, memory_key),
                )
                if cursor.rowcount:
                    valid_to = when if status in {MemoryStatus.SUPERSEDED, MemoryStatus.RETIRED} else None
                    db.execute(
                        """UPDATE memory_revisions
                        SET status=?, valid_to=CASE WHEN ? IS NULL THEN valid_to ELSE COALESCE(valid_to, ?) END
                        WHERE id=(SELECT latest_revision_id FROM memory_current WHERE memory_key=?)""",
                        (status.value, valid_to, valid_to, memory_key),
                    )
            return cursor.rowcount > 0

    def add_memory_link(self, link: MemoryLinkIn) -> None:
            with self._connect() as db:
                db.execute(
                    "INSERT OR REPLACE INTO memory_links VALUES (?, ?, ?, ?)",
                    (link.from_memory_key, link.relation, link.to_memory_key, link.confidence),
                )

    def get_memory(self, memory_key: str, revision: str | None = None) -> MemoryObject:
            with self._connect() as db:
                if revision:
                    row = db.execute(
                        "SELECT * FROM memory_revisions WHERE memory_key=? AND revision=?",
                        (memory_key, revision),
                    ).fetchone()
                else:
                    row = db.execute(
                        """SELECT m.*, c.status AS current_status FROM memory_revisions m
                        JOIN memory_current c ON c.latest_revision_id=m.id
                        WHERE c.memory_key=?""",
                        (memory_key,),
                    ).fetchone()
            if not row:
                raise KeyError(memory_key)
            return self._row_to_memory(
                row, status_override=row["current_status"] if not revision else None
            )

    def memory_timeline(self, memory_key: str, principal: Principal) -> list[MemoryObject]:
            with self._connect() as db:
                rows = db.execute(
                    "SELECT * FROM memory_revisions WHERE memory_key=? ORDER BY updated_at DESC",
                    (memory_key,),
                ).fetchall()
            memories = [self._row_to_memory(row) for row in rows]
            return [item for item in memories if self._is_memory_accessible(item, principal)]

    def accessible_memories(
            self, principal: Principal, statuses: set[MemoryStatus] | None = None
        ) -> list[MemoryObject]:
            with self._connect() as db:
                rows = db.execute(
                    """SELECT m.*, c.status AS current_status FROM memory_revisions m
                    JOIN memory_current c ON c.latest_revision_id=m.id"""
                ).fetchall()
            memories = [self._row_to_memory(row, status_override=row["current_status"]) for row in rows]
            if statuses:
                memories = [item for item in memories if item.status in statuses]
            return [item for item in memories if self._is_memory_accessible(item, principal)]

    @staticmethod
    def _is_memory_accessible(memory: MemoryObject, principal: Principal) -> bool:
            if memory.classification == Classification.PROHIBITED:
                return False
            return not memory.allowed_groups or bool(memory.allowed_groups.intersection(principal.groups))

    def search_memories(
            self,
            query: str,
            principal: Principal,
            *,
            repository: str | None = None,
            resource_ids: Iterable[str] = (),
            memory_types: set[MemoryType] | None = None,
            statuses: set[MemoryStatus] | None = None,
            limit: int = 30,
        ) -> list[tuple[MemoryObject, float, list[str]]]:
            query_terms = _terms(query)
            resources = set(resource_ids)
            scored: list[tuple[MemoryObject, float, list[str]]] = []
            for memory in self.accessible_memories(
                principal, statuses or {MemoryStatus.ACTIVE, MemoryStatus.CONTESTED}
            ):
                if memory_types and memory.memory_type not in memory_types:
                    continue
                title_terms = _terms(memory.title)
                body_terms = _terms(" ".join([memory.summary, memory.detail]))
                tag_terms = {tag.lower() for tag in memory.tags}
                overlap = len(query_terms.intersection(body_terms))
                title_overlap = len(query_terms.intersection(title_terms))
                tag_overlap = len(query_terms.intersection(tag_terms))
                denominator = math.sqrt(max(1, len(query_terms)) * max(1, len(body_terms)))
                score = overlap / denominator + title_overlap * 0.35 + tag_overlap * 0.25
                reasons: list[str] = []
                if overlap or title_overlap or tag_overlap:
                    reasons.append("semantic_relevance")
                if repository and repository in memory.repository_ids:
                    score += 1.0
                    reasons.append("repository_match")
                resource_matches = resources.intersection(memory.resource_ids)
                if resource_matches:
                    score += min(1.5, 0.5 * len(resource_matches))
                    reasons.append("resource_match")
                score += memory.confidence * 0.5
                if memory.status == MemoryStatus.CONTESTED:
                    score -= 0.15
                    reasons.append("contested")
                age_days = max(0.0, (datetime.now(timezone.utc) - memory.updated_at).total_seconds() / 86400)
                score += 0.1 / (1.0 + age_days / 365.0)
                if score > 0.05:
                    scored.append((memory, score, reasons or ["confidence_prior"]))
            scored.sort(key=lambda pair: pair[1], reverse=True)
            return scored[:limit]

    def memory_graph_expand(
            self, seed_keys: Iterable[str], principal: Principal, depth: int = 2
        ) -> list[tuple[MemoryObject, int, str]]:
            accessible = {item.memory_key: item for item in self.accessible_memories(principal)}
            queue = deque((key, 0) for key in seed_keys if key in accessible)
            seen = {key for key, _ in queue}
            output: list[tuple[MemoryObject, int, str]] = []
            with self._connect() as db:
                while queue:
                    key, distance = queue.popleft()
                    if distance >= depth:
                        continue
                    rows = db.execute(
                        """SELECT from_memory_key, relation, to_memory_key
                        FROM memory_links WHERE from_memory_key=? OR to_memory_key=?""",
                        (key, key),
                    ).fetchall()
                    for row in rows:
                        neighbour = (
                            row["to_memory_key"] if row["from_memory_key"] == key else row["from_memory_key"]
                        )
                        if neighbour not in accessible or neighbour in seen:
                            continue
                        seen.add(neighbour)
                        output.append((accessible[neighbour], distance + 1, row["relation"]))
                        queue.append((neighbour, distance + 1))
            return output

    def memory_statistics(self, principal: Principal) -> dict[str, object]:
            memories = self.accessible_memories(principal)
            by_type: dict[str, int] = {}
            by_status: dict[str, int] = {}
            for item in memories:
                by_type[item.memory_type.value] = by_type.get(item.memory_type.value, 0) + 1
                by_status[item.status.value] = by_status.get(item.status.value, 0) + 1
            return {
                "total": len(memories),
                "by_type": by_type,
                "by_status": by_status,
                "average_confidence": (
                    round(sum(item.confidence for item in memories) / len(memories), 4)
                    if memories
                    else 0.0
                ),
            }

    def all_current_memories(self) -> list[MemoryObject]:
            """Return current memory objects without applying a principal ACL.

            This is reserved for the centrally authorised maintenance worker. User-facing
            retrieval must continue to use ``accessible_memories``.
            """
            with self._connect() as db:
                rows = db.execute(
                    """SELECT m.*, c.status AS current_status FROM memory_revisions m
                    JOIN memory_current c ON c.latest_revision_id=m.id"""
                ).fetchall()
            return [
                self._row_to_memory(row, status_override=row["current_status"])
                for row in rows
            ]

    def pending_memory_observations(
            self,
            *,
            since: datetime | None = None,
            repository_ids: Iterable[str] = (),
        ) -> list[MemoryObservation]:
            repositories = set(repository_ids)
            clauses = ["status='pending'"]
            params: list[object] = []
            if since is not None:
                clauses.append("observed_at>=?")
                params.append(since.isoformat())
            query = "SELECT * FROM memory_observations WHERE " + " AND ".join(clauses)
            query += " ORDER BY subject_key, observed_at"
            with self._connect() as db:
                rows = db.execute(query, params).fetchall()
            observations = [self._row_to_observation(row) for row in rows]
            if repositories:
                observations = [item for item in observations if item.repository_id in repositories]
            return observations

    def memory_observation_statistics(
            self,
            *,
            since: datetime | None = None,
            repository_ids: Iterable[str] = (),
        ) -> dict[str, object]:
            observations = self.pending_memory_observations(
                since=since,
                repository_ids=repository_ids,
            )
            return {
                "pending_observations": len(observations),
                "pending_subjects": len({item.subject_key for item in observations}),
                "contradictory_observations": sum(
                    1 for item in observations if item.relationship == "contradicts"
                ),
                "superseding_observations": sum(
                    1 for item in observations if item.relationship == "supersedes"
                ),
            }

    def inactive_resource_ids(self, resource_ids: Iterable[str]) -> set[str]:
            values = set(resource_ids)
            if not values:
                return set()
            marks = ",".join("?" for _ in values)
            with self._connect() as db:
                rows = db.execute(
                    f"SELECT resource_id FROM resource_status WHERE active=0 AND resource_id IN ({marks})",
                    list(values),
                ).fetchall()
            return {row["resource_id"] for row in rows}

    def record_memory_maintenance_run(
            self,
            *,
            run_id: str,
            scope_key: str,
            started_at: datetime,
            completed_at: datetime,
            applied: bool,
            report: dict,
        ) -> None:
            with self._connect() as db:
                db.execute(
                    """INSERT OR REPLACE INTO memory_maintenance_runs
                    (run_id, scope_key, started_at, completed_at, applied, report_json)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        run_id,
                        scope_key,
                        started_at.isoformat(),
                        completed_at.isoformat(),
                        int(applied),
                        json.dumps(report, sort_keys=True),
                    ),
                )

    def latest_memory_maintenance_run(
            self, scope_key: str, *, applied_only: bool = True
        ) -> dict[str, object] | None:
            query = """SELECT * FROM memory_maintenance_runs WHERE scope_key=?"""
            params: list[object] = [scope_key]
            if applied_only:
                query += " AND applied=1"
            query += " ORDER BY completed_at DESC LIMIT 1"
            with self._connect() as db:
                row = db.execute(query, params).fetchone()
            if not row:
                return None
            return {
                "run_id": row["run_id"],
                "scope_key": row["scope_key"],
                "started_at": datetime.fromisoformat(row["started_at"]),
                "completed_at": datetime.fromisoformat(row["completed_at"]),
                "applied": bool(row["applied"]),
                "report": json.loads(row["report_json"]),
            }

    def upsert_memory_index(
            self,
            *,
            scope_key: str,
            index_id: str,
            generated_at: datetime,
            content_hash: str,
            index: dict,
        ) -> None:
            with self._connect() as db:
                db.execute(
                    """INSERT INTO memory_indexes
                    (scope_key, index_id, generated_at, content_hash, index_json)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(scope_key) DO UPDATE SET
                        index_id=excluded.index_id,
                        generated_at=excluded.generated_at,
                        content_hash=excluded.content_hash,
                        index_json=excluded.index_json""",
                    (
                        scope_key,
                        index_id,
                        generated_at.isoformat(),
                        content_hash,
                        json.dumps(index, sort_keys=True),
                    ),
                )

    def get_memory_index(self, scope_key: str) -> dict[str, object] | None:
            with self._connect() as db:
                row = db.execute(
                    "SELECT * FROM memory_indexes WHERE scope_key=?",
                    (scope_key,),
                ).fetchone()
            if not row:
                return None
            return json.loads(row["index_json"])

    @staticmethod
    def _row_to_observation(row: sqlite3.Row) -> MemoryObservation:
            return MemoryObservation(
                id=row["id"],
                subject_key=row["subject_key"],
                memory_type=MemoryType(row["memory_type"]),
                statement=row["statement"],
                detail=row["detail"],
                source=row["source"],
                resource_id=row["resource_id"],
                repository_id=row["repository_id"],
                author=row["author"],
                authority=float(row["authority"]),
                evidence_type=row["evidence_type"],
                relationship=row["relationship"],
                classification=Classification(row["classification"]),
                allowed_groups=set(json.loads(row["allowed_groups"])),
                observed_at=datetime.fromisoformat(row["observed_at"]),
                status=row["status"],
                content_hash=row["content_hash"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )

    @staticmethod
    def _row_to_memory(
            row: sqlite3.Row, status_override: str | None = None
        ) -> MemoryObject:
            from engineering_intelligence.domain.models import MemoryEvidence

            return MemoryObject(
                id=row["id"],
                memory_key=row["memory_key"],
                memory_type=MemoryType(row["memory_type"]),
                title=row["title"],
                summary=row["summary"],
                detail=row["detail"],
                owner=row["owner"],
                repository_ids=set(json.loads(row["repository_ids"])),
                resource_ids=set(json.loads(row["resource_ids"])),
                business_capabilities=set(json.loads(row["business_capabilities"])),
                source_refs=set(json.loads(row["source_refs"])),
                evidence=[MemoryEvidence.model_validate(item) for item in json.loads(row["evidence_json"])],
                tags=set(json.loads(row["tags"])),
                classification=Classification(row["classification"]),
                allowed_groups=set(json.loads(row["allowed_groups"])),
                confidence=float(row["confidence"]),
                confidence_reason=row["confidence_reason"],
                status=MemoryStatus(status_override or row["status"]),
                valid_from=datetime.fromisoformat(row["valid_from"]),
                valid_to=datetime.fromisoformat(row["valid_to"]) if row["valid_to"] else None,
                revision=row["revision"],
                supersedes=set(json.loads(row["supersedes"])),
                updated_at=datetime.fromisoformat(row["updated_at"]),
                created_at=datetime.fromisoformat(row["created_at"]),
                content_hash=row["content_hash"],
            )
