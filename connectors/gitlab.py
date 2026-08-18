from __future__ import annotations

from urllib.parse import quote

import httpx


class GitLabConnector:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(
            base_url=self.base_url,
            headers={"PRIVATE-TOKEN": token},
            timeout=20,
            follow_redirects=False,
        )

    def read_file(self, project: str, path: str, ref: str = "main") -> str:
        response = self.client.get(
            f"/api/v4/projects/{quote(project, safe='')}/repository/files/{quote(path, safe='')}/raw",
            params={"ref": ref},
        )
        response.raise_for_status()
        return response.text

    def merge_request(self, project: str, iid: int) -> dict:
        response = self.client.get(
            f"/api/v4/projects/{quote(project, safe='')}/merge_requests/{iid}"
        )
        response.raise_for_status()
        return response.json()

    def merge_request_changes(self, project: str, iid: int) -> dict:
        response = self.client.get(
            f"/api/v4/projects/{quote(project, safe='')}/merge_requests/{iid}/changes"
        )
        response.raise_for_status()
        return response.json()
