from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from engineering_intelligence.connectors.atlassian import AtlassianConnector
from engineering_intelligence.connectors.base import SourceRecord
from engineering_intelligence.connectors.servicenow import ServiceNowConnector
from engineering_intelligence.connectors.text import adf_to_text, html_to_text


def _parse_time(value: Any) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


class JiraSourceConnector:
    source = "jira"

    def __init__(self, connector: AtlassianConnector):
        self.connector = connector

    def fetch(self, resource_id: str) -> SourceRecord:
        payload = self.connector.issue(resource_id)
        fields = payload.get("fields", {})
        content = {
            "issue_key": payload.get("key"),
            "summary": fields.get("summary"),
            "description": adf_to_text(fields.get("description")),
            "status": (fields.get("status") or {}).get("name"),
            "issue_type": (fields.get("issuetype") or {}).get("name"),
            "labels": fields.get("labels", []),
            "components": [value.get("name") for value in fields.get("components", [])],
            "updated": fields.get("updated"),
        }
        return SourceRecord(
            source=self.source,
            resource_id=resource_id,
            title=f"Jira {resource_id}: {fields.get('summary', '')}",
            content=json.dumps(content, indent=2, ensure_ascii=False),
            revision=str(fields.get("updated") or "latest"),
            updated_at=_parse_time(fields.get("updated")),
            tags={"jira", resource_id, *fields.get("labels", [])},
        )


class ConfluenceSourceConnector:
    source = "confluence"

    def __init__(self, connector: AtlassianConnector):
        self.connector = connector

    def fetch(self, resource_id: str) -> SourceRecord:
        payload = self.connector.page(resource_id)
        body = payload.get("body", {})
        storage = body.get("storage") if isinstance(body, dict) else None
        if isinstance(storage, dict):
            storage = storage.get("value", "")
        version = payload.get("version", {})
        return SourceRecord(
            source=self.source,
            resource_id=resource_id,
            title=str(payload.get("title") or f"Confluence page {resource_id}"),
            content=html_to_text(str(storage or "")),
            revision=str(version.get("number") or "latest"),
            updated_at=_parse_time(version.get("createdAt")),
            tags={"confluence", resource_id},
        )


class ServiceNowIncidentConnector:
    source = "servicenow"

    def __init__(self, connector: ServiceNowConnector):
        self.connector = connector

    def fetch(self, resource_id: str) -> SourceRecord:
        payload = self.connector.incident(resource_id)
        content = {
            "number": payload.get("number"),
            "short_description": payload.get("short_description"),
            "description": payload.get("description"),
            "cause": payload.get("cause"),
            "close_notes": payload.get("close_notes"),
            "problem_id": payload.get("problem_id"),
            "business_service": payload.get("business_service"),
            "service_offering": payload.get("service_offering"),
            "configuration_item": payload.get("cmdb_ci"),
            "assignment_group": payload.get("assignment_group"),
            "priority": payload.get("priority"),
            "state": payload.get("state"),
            "opened_at": payload.get("opened_at"),
            "closed_at": payload.get("closed_at"),
            "updated": payload.get("sys_updated_on"),
        }
        updated = payload.get("sys_updated_on") or payload.get("closed_at")
        return SourceRecord(
            source=self.source,
            resource_id=resource_id,
            title=f"Incident {resource_id}: {payload.get('short_description', '')}",
            content=json.dumps(content, indent=2, ensure_ascii=False, default=str),
            revision=str(updated or "latest"),
            updated_at=_parse_time(updated),
            tags={"servicenow", "incident", resource_id},
        )
