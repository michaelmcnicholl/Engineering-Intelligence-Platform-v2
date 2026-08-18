from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone

from engineering_intelligence.domain.models import (
    Classification,
)

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:#-]{1,}")

def _terms(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text)}

class OperationalRepositoryMixin:
    def mark_event(self, event_id: str) -> bool:
            try:
                with self._connect() as db:
                    db.execute(
                        "INSERT INTO processed_events VALUES (?, ?)",
                        (event_id, datetime.now(timezone.utc).isoformat()),
                    )
                return True
            except sqlite3.IntegrityError:
                return False

    def register_snapshot_segment(
            self,
            snapshot_id: str,
            segment_index: int,
            segment_count: int,
            bundle_hash: str,
        ) -> bool:
            try:
                with self._connect() as db:
                    db.execute(
                        "INSERT INTO repository_snapshot_segments VALUES (?, ?, ?, ?, ?)",
                        (
                            snapshot_id,
                            segment_index,
                            segment_count,
                            bundle_hash,
                            datetime.now(timezone.utc).isoformat(),
                        ),
                    )
                return True
            except sqlite3.IntegrityError:
                return False

    def snapshot_segment_progress(self, snapshot_id: str) -> tuple[int, int, str]:
            with self._connect() as db:
                rows = db.execute(
                    "SELECT segment_count, bundle_hash FROM repository_snapshot_segments WHERE snapshot_id=? ORDER BY segment_index",
                    (snapshot_id,),
                ).fetchall()
            if not rows:
                return 0, 0, ""
            expected = max(row["segment_count"] for row in rows)
            combined = hashlib.sha256(
                "".join(row["bundle_hash"] for row in rows).encode("ascii")
            ).hexdigest()
            return len(rows), expected, combined

    def register_snapshot(
            self,
            snapshot_id: str,
            repository_id: str,
            revision: str,
            generated_at: str,
            bundle_hash: str,
            source_references: dict,
            statistics: dict,
            status: str = "accepted",
        ) -> None:
            with self._connect() as db:
                db.execute(
                    """
                    INSERT INTO repository_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(snapshot_id) DO NOTHING
                    """,
                    (
                        snapshot_id,
                        repository_id,
                        revision,
                        generated_at,
                        datetime.now(timezone.utc).isoformat(),
                        bundle_hash,
                        json.dumps(source_references, sort_keys=True),
                        json.dumps(statistics, sort_keys=True),
                        status,
                    ),
                )

    def snapshot_exists(self, snapshot_id: str) -> bool:
            with self._connect() as db:
                row = db.execute(
                    "SELECT 1 FROM repository_snapshots WHERE snapshot_id=?", (snapshot_id,)
                ).fetchone()
            return bool(row)

    def queue_enrichment(
            self,
            source: str,
            resource_id: str,
            repository_id: str,
            allowed_groups: set[str],
            classification: Classification,
        ) -> None:
            now = datetime.now(timezone.utc).isoformat()
            with self._connect() as db:
                db.execute(
                    """
                    INSERT INTO enrichment_queue(
                        source, resource_id, repository_id, allowed_groups, classification,
                        status, attempts, last_error, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', 0, '', ?)
                    ON CONFLICT(source, resource_id, repository_id) DO UPDATE SET
                        allowed_groups=excluded.allowed_groups,
                        classification=excluded.classification,
                        status=CASE WHEN enrichment_queue.status='complete' THEN 'complete' ELSE 'pending' END,
                        updated_at=excluded.updated_at
                    """,
                    (
                        source,
                        resource_id,
                        repository_id,
                        json.dumps(sorted(allowed_groups)),
                        classification.value,
                        now,
                    ),
                )

    def pending_enrichment(self, limit: int = 100) -> list[dict]:
            with self._connect() as db:
                rows = db.execute(
                    """
                    SELECT * FROM enrichment_queue
                    WHERE status IN ('pending', 'failed') AND attempts < 5
                    ORDER BY updated_at LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [
                {
                    "source": row["source"],
                    "resource_id": row["resource_id"],
                    "repository_id": row["repository_id"],
                    "allowed_groups": set(json.loads(row["allowed_groups"])),
                    "classification": Classification(row["classification"]),
                    "attempts": row["attempts"],
                }
                for row in rows
            ]

    def complete_enrichment(self, source: str, resource_id: str, repository_id: str) -> None:
            with self._connect() as db:
                db.execute(
                    """
                    UPDATE enrichment_queue SET status='complete', updated_at=?
                    WHERE source=? AND resource_id=? AND repository_id=?
                    """,
                    (datetime.now(timezone.utc).isoformat(), source, resource_id, repository_id),
                )

    def fail_enrichment(self, source: str, resource_id: str, repository_id: str, error: str) -> None:
            with self._connect() as db:
                db.execute(
                    """
                    UPDATE enrichment_queue
                    SET status='failed', attempts=attempts+1, last_error=?, updated_at=?
                    WHERE source=? AND resource_id=? AND repository_id=?
                    """,
                    (
                        error[:1000],
                        datetime.now(timezone.utc).isoformat(),
                        source,
                        resource_id,
                        repository_id,
                    ),
                )
