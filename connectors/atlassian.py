from __future__ import annotations

import httpx


class AtlassianConnector:
    def __init__(self, jira_base_url: str, confluence_base_url: str, email: str, token: str):
        auth = (email, token)
        self.jira = httpx.Client(
            base_url=jira_base_url.rstrip("/"), auth=auth, timeout=20, follow_redirects=False
        )
        self.confluence = httpx.Client(
            base_url=confluence_base_url.rstrip("/"), auth=auth, timeout=20, follow_redirects=False
        )

    def issue(self, issue_key: str) -> dict:
        response = self.jira.get(
            f"/rest/api/3/issue/{issue_key}",
            params={"expand": "names,schema,changelog"},
        )
        response.raise_for_status()
        return response.json()

    def page(self, page_id: str) -> dict:
        response = self.confluence.get(
            f"/api/v2/pages/{page_id}", params={"body-format": "storage"}
        )
        response.raise_for_status()
        return response.json()
