from __future__ import annotations

import json
from datetime import datetime, timezone

from engineering_intelligence.domain.models import Classification, DocumentIn
from engineering_intelligence.persistence.interfaces import DocumentRepository


def ingest_gitlab_event(store: DocumentRepository, payload: dict, event_id: str) -> str:
    project = payload.get("project", {})
    project_path = project.get("path_with_namespace") or project.get("web_url") or "unknown-project"
    kind = payload.get("object_kind", "gitlab_event")
    commits = payload.get("commits", [])
    content = {
        "event": kind,
        "project": project_path,
        "ref": payload.get("ref"),
        "checkout_sha": payload.get("checkout_sha"),
        "user": payload.get("user_username") or payload.get("user_name"),
        "commits": [
            {
                "id": commit.get("id"),
                "title": commit.get("title") or commit.get("message"),
                "added": commit.get("added", []),
                "modified": commit.get("modified", []),
                "removed": commit.get("removed", []),
            }
            for commit in commits
        ],
        "object_attributes": payload.get("object_attributes"),
    }
    document = store.upsert_document(
        DocumentIn(
            source="gitlab-webhook",
            resource_id=event_id,
            title=f"GitLab {kind}: {project_path}",
            content=json.dumps(content, indent=2, default=str),
            classification=Classification.INTERNAL,
            tags={"gitlab", kind, project_path},
            revision=payload.get("checkout_sha") or str(payload.get("object_attributes", {}).get("updated_at", "latest")),
            authoritative=False,
            updated_at=datetime.now(timezone.utc),
        )
    )
    return document.id


def ingest_jira_event(store: DocumentRepository, payload: dict, event_id: str) -> str:
    issue = payload.get("issue", {})
    fields = issue.get("fields", {})
    issue_key = issue.get("key") or event_id
    content = {
        "event": payload.get("webhookEvent"),
        "issue_key": issue_key,
        "summary": fields.get("summary"),
        "description": fields.get("description"),
        "status": (fields.get("status") or {}).get("name"),
        "labels": fields.get("labels", []),
        "changelog": payload.get("changelog"),
    }
    document = store.upsert_document(
        DocumentIn(
            source="jira-webhook",
            resource_id=issue_key,
            title=f"Jira {issue_key}: {fields.get('summary', '')}",
            content=json.dumps(content, indent=2, default=str),
            classification=Classification.INTERNAL,
            tags={"jira", issue_key, *fields.get("labels", [])},
            revision=str(fields.get("updated") or payload.get("timestamp") or "latest"),
            authoritative=True,
            updated_at=datetime.now(timezone.utc),
        )
    )
    return document.id
