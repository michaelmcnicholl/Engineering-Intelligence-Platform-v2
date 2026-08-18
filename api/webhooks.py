from __future__ import annotations

import hmac

from fastapi import APIRouter, Header, HTTPException, Request

from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import get_store
from engineering_intelligence.ingestion.events import ingest_gitlab_event, ingest_jira_event
from engineering_intelligence.security.webhooks import verify_gitlab_signature

router = APIRouter(prefix="/v1/webhooks", tags=["webhooks"])


@router.post("/gitlab", status_code=202)
async def gitlab_webhook(
    request: Request,
    webhook_id: str | None = Header(default=None, alias="webhook-id"),
    webhook_timestamp: str | None = Header(default=None, alias="webhook-timestamp"),
    webhook_signature: str | None = Header(default=None, alias="webhook-signature"),
    x_gitlab_token: str | None = Header(default=None, alias="X-Gitlab-Token"),
):
    settings = get_settings()
    body = await request.body()
    verified = False
    event_id = webhook_id or request.headers.get("X-Gitlab-Event-UUID")

    if settings.gitlab_webhook_signing_token and webhook_id and webhook_timestamp and webhook_signature:
        verified = verify_gitlab_signature(
            settings.gitlab_webhook_signing_token,
            webhook_id,
            webhook_timestamp,
            body,
            webhook_signature,
            settings.webhook_max_age_seconds,
        )
    elif settings.gitlab_webhook_secret_token and x_gitlab_token:
        verified = hmac.compare_digest(settings.gitlab_webhook_secret_token, x_gitlab_token)

    if not verified and settings.app_env != "development":
        raise HTTPException(status_code=401, detail="Invalid GitLab webhook signature")
    if not event_id:
        raise HTTPException(status_code=400, detail="GitLab event identifier is required")

    store = get_store()
    if not store.mark_event(event_id):
        return {"status": "duplicate", "event_id": event_id}
    payload = await request.json()
    document_id = ingest_gitlab_event(store, payload, event_id)
    return {"status": "accepted", "event_id": event_id, "document_id": document_id}


@router.post("/jira", status_code=202)
async def jira_webhook(
    request: Request,
    event_id: str | None = Header(default=None, alias="X-Atlassian-Webhook-Identifier"),
):
    if not event_id:
        raise HTTPException(status_code=400, detail="X-Atlassian-Webhook-Identifier is required")
    store = get_store()
    if not store.mark_event(event_id):
        return {"status": "duplicate", "event_id": event_id}
    payload = await request.json()
    document_id = ingest_jira_event(store, payload, event_id)
    return {"status": "accepted", "event_id": event_id, "document_id": document_id}
