from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:#-]{1,}")

def _terms(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text)}

class AuditRepositoryMixin:
    def append_audit(self, request_id: str, record: dict, key: str) -> str:
            import hmac

            payload = json.dumps(record, sort_keys=True, separators=(",", ":"))
            with self._lock, self._connect() as db:
                previous = db.execute(
                    "SELECT record_hash FROM audit ORDER BY sequence DESC LIMIT 1"
                ).fetchone()
                previous_hash = previous["record_hash"] if previous else "GENESIS"
                digest = hmac.new(
                    key.encode(), f"{previous_hash}.{payload}".encode(), hashlib.sha256
                ).hexdigest()
                db.execute(
                    "INSERT INTO audit(request_id, record_json, previous_hash, record_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        request_id,
                        payload,
                        previous_hash,
                        digest,
                        datetime.now(timezone.utc).isoformat(),
                    ),
                )
            return digest

    def audit_records(self, request_id: str) -> list[dict]:
            with self._connect() as db:
                rows = db.execute(
                    "SELECT * FROM audit WHERE request_id=? ORDER BY sequence", (request_id,)
                ).fetchall()
            return [
                {
                    "sequence": row["sequence"],
                    "record": json.loads(row["record_json"]),
                    "previous_hash": row["previous_hash"],
                    "record_hash": row["record_hash"],
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
