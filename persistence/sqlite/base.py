from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_./:#-]{1,}")

def _terms(text: str) -> set[str]:
    return {token.lower() for token in _TOKEN_RE.findall(text)}

class SQLiteDatabase:
    def __init__(self, path: str):
            self.path = path
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._lock = threading.RLock()
            self._init_schema()

    def _connect(self) -> sqlite3.Connection:
            connection = sqlite3.connect(self.path, check_same_thread=False)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys=ON")
            return connection

    @staticmethod
    def _ensure_column(db: sqlite3.Connection, table: str, column: str, definition: str) -> None:
            existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _init_schema(self) -> None:
            with self._connect() as db:
                db.executescript(
                    """
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE IF NOT EXISTS documents (
                        id TEXT PRIMARY KEY,
                        source TEXT NOT NULL,
                        resource_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT NOT NULL,
                        classification TEXT NOT NULL,
                        allowed_groups TEXT NOT NULL,
                        tags TEXT NOT NULL,
                        revision TEXT NOT NULL,
                        authoritative INTEGER NOT NULL,
                        updated_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        UNIQUE(source, resource_id, revision)
                    );
                    CREATE TABLE IF NOT EXISTS resource_status (
                        source TEXT NOT NULL,
                        resource_id TEXT NOT NULL,
                        active INTEGER NOT NULL,
                        latest_document_id TEXT,
                        updated_at TEXT NOT NULL,
                        snapshot_id TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY(source, resource_id)
                    );
                    CREATE TABLE IF NOT EXISTS edges (
                        from_id TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        to_id TEXT NOT NULL,
                        provenance TEXT NOT NULL DEFAULT 'EXTRACTED',
                        confidence REAL NOT NULL DEFAULT 1.0,
                        source_resource_id TEXT NOT NULL DEFAULT '',
                        source_path TEXT NOT NULL DEFAULT '',
                        source_line INTEGER,
                        rationale TEXT NOT NULL DEFAULT '',
                        UNIQUE(from_id, relation, to_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_id);
                    CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_id);
                    CREATE INDEX IF NOT EXISTS idx_edges_relation ON edges(relation);
                    CREATE TABLE IF NOT EXISTS processed_events (
                        event_id TEXT PRIMARY KEY,
                        processed_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS repository_snapshot_segments (
                        snapshot_id TEXT NOT NULL,
                        segment_index INTEGER NOT NULL,
                        segment_count INTEGER NOT NULL,
                        bundle_hash TEXT NOT NULL,
                        received_at TEXT NOT NULL,
                        PRIMARY KEY(snapshot_id, segment_index)
                    );
                    CREATE TABLE IF NOT EXISTS repository_snapshots (
                        snapshot_id TEXT PRIMARY KEY,
                        repository_id TEXT NOT NULL,
                        revision TEXT NOT NULL,
                        generated_at TEXT NOT NULL,
                        received_at TEXT NOT NULL,
                        bundle_hash TEXT NOT NULL,
                        source_references_json TEXT NOT NULL,
                        statistics_json TEXT NOT NULL,
                        status TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS enrichment_queue (
                        source TEXT NOT NULL,
                        resource_id TEXT NOT NULL,
                        repository_id TEXT NOT NULL,
                        allowed_groups TEXT NOT NULL,
                        classification TEXT NOT NULL,
                        status TEXT NOT NULL,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        last_error TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY(source, resource_id, repository_id)
                    );
                    CREATE TABLE IF NOT EXISTS audit (
                        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                        request_id TEXT NOT NULL,
                        record_json TEXT NOT NULL,
                        previous_hash TEXT NOT NULL,
                        record_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_revisions (
                        id TEXT PRIMARY KEY,
                        memory_key TEXT NOT NULL,
                        memory_type TEXT NOT NULL,
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        detail TEXT NOT NULL,
                        owner TEXT NOT NULL,
                        repository_ids TEXT NOT NULL,
                        resource_ids TEXT NOT NULL,
                        business_capabilities TEXT NOT NULL,
                        source_refs TEXT NOT NULL,
                        evidence_json TEXT NOT NULL,
                        tags TEXT NOT NULL,
                        classification TEXT NOT NULL,
                        allowed_groups TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        confidence_reason TEXT NOT NULL,
                        status TEXT NOT NULL,
                        valid_from TEXT NOT NULL,
                        valid_to TEXT,
                        revision TEXT NOT NULL,
                        supersedes TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        UNIQUE(memory_key, revision)
                    );
                    CREATE TABLE IF NOT EXISTS memory_current (
                        memory_key TEXT PRIMARY KEY,
                        latest_revision_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS memory_links (
                        from_memory_key TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        to_memory_key TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        UNIQUE(from_memory_key, relation, to_memory_key)
                    );
                    CREATE INDEX IF NOT EXISTS idx_memory_repository ON memory_revisions(memory_key, memory_type);
                    CREATE INDEX IF NOT EXISTS idx_memory_current_status ON memory_current(status);
                    CREATE TABLE IF NOT EXISTS memory_observations (
                        id TEXT PRIMARY KEY,
                        subject_key TEXT NOT NULL,
                        memory_type TEXT NOT NULL,
                        statement TEXT NOT NULL,
                        detail TEXT NOT NULL,
                        source TEXT NOT NULL,
                        resource_id TEXT NOT NULL,
                        repository_id TEXT NOT NULL,
                        author TEXT NOT NULL,
                        authority REAL NOT NULL,
                        evidence_type TEXT NOT NULL,
                        relationship TEXT NOT NULL,
                        classification TEXT NOT NULL,
                        allowed_groups TEXT NOT NULL,
                        observed_at TEXT NOT NULL,
                        status TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE(subject_key, source, resource_id, content_hash)
                    );
                    CREATE INDEX IF NOT EXISTS idx_memory_observation_subject
                        ON memory_observations(subject_key, status);
                    CREATE TABLE IF NOT EXISTS memory_maintenance_runs (
                        run_id TEXT PRIMARY KEY,
                        scope_key TEXT NOT NULL,
                        started_at TEXT NOT NULL,
                        completed_at TEXT NOT NULL,
                        applied INTEGER NOT NULL,
                        report_json TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_memory_maintenance_scope
                        ON memory_maintenance_runs(scope_key, completed_at);
                    CREATE TABLE IF NOT EXISTS memory_indexes (
                        scope_key TEXT PRIMARY KEY,
                        index_id TEXT NOT NULL,
                        generated_at TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        index_json TEXT NOT NULL
                    );
                    """
                )
                self._ensure_column(db, "edges", "provenance", "TEXT NOT NULL DEFAULT 'EXTRACTED'")
                self._ensure_column(db, "edges", "source_resource_id", "TEXT NOT NULL DEFAULT ''")
                self._ensure_column(db, "edges", "source_path", "TEXT NOT NULL DEFAULT ''")
                self._ensure_column(db, "edges", "source_line", "INTEGER")
                self._ensure_column(db, "edges", "rationale", "TEXT NOT NULL DEFAULT ''")
                db.execute("CREATE INDEX IF NOT EXISTS idx_edges_from ON edges(from_id)")
                db.execute("CREATE INDEX IF NOT EXISTS idx_edges_to ON edges(to_id)")
                db.execute("CREATE INDEX IF NOT EXISTS idx_edges_relation ON edges(relation)")

                db.execute(
                    """
                    INSERT OR IGNORE INTO resource_status(
                        source, resource_id, active, latest_document_id, updated_at, snapshot_id
                    )
                    SELECT d.source, d.resource_id, 1, d.id, d.updated_at, ''
                    FROM documents d
                    WHERE d.updated_at = (
                        SELECT MAX(d2.updated_at) FROM documents d2
                        WHERE d2.source=d.source AND d2.resource_id=d.resource_id
                    )
                    """
                )
