from __future__ import annotations

import gzip
import hashlib
import json

from fastapi import APIRouter, Header, HTTPException, Request

from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import get_store
from engineering_intelligence.ingestion.repositories import (
    SnapshotValidationError,
    ingest_repository_snapshot,
)
from engineering_intelligence.security.scanner import verify_scanner_signature

router = APIRouter(prefix="/v1", tags=["repository-ingestion"])


@router.post("/repository-snapshots", status_code=202)
async def ingest_snapshot(
    request: Request,
    x_context_timestamp: str | None = Header(default=None, alias="X-Context-Timestamp"),
    x_context_key_id: str | None = Header(default=None, alias="X-Context-Key-Id"),
    x_context_signature: str | None = Header(default=None, alias="X-Context-Signature"),
):
    settings = get_settings()
    payload = await request.body()
    if len(payload) > settings.scanner_max_bundle_bytes:
        raise HTTPException(status_code=413, detail="Repository snapshot exceeds size limit")

    verified = bool(
        x_context_timestamp
        and x_context_key_id
        and x_context_signature
        and verify_scanner_signature(
            payload,
            timestamp=x_context_timestamp,
            key_id=x_context_key_id,
            signature=x_context_signature,
            keys_json=settings.scanner_hmac_keys_json,
            max_age_seconds=settings.scanner_max_clock_skew_seconds,
        )
    )
    if not verified and settings.app_env != "development":
        raise HTTPException(status_code=401, detail="Invalid repository scanner signature")

    try:
        raw = gzip.decompress(payload)
        snapshot = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid gzip JSON repository snapshot") from exc

    try:
        try:
            repository_policy = json.loads(settings.repository_policy_json)
        except json.JSONDecodeError:
            repository_policy = {}
        return ingest_repository_snapshot(
            get_store(),
            snapshot,
            bundle_hash=hashlib.sha256(payload).hexdigest(),
            max_chunks=settings.scanner_max_chunks,
            repository_policy=repository_policy,
            require_registered_repository=settings.scanner_require_registered_repository,
            queue_remote_enrichment=settings.auto_queue_remote_enrichment,
            settings=settings,
        )
    except SnapshotValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
