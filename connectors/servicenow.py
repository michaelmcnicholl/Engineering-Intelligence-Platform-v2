from __future__ import annotations

import httpx


class ServiceNowConnector:
    """Minimal read-only ServiceNow Table API adapter.

    Production deployment should use EC workload identity, an allow-listed integration
    account and source ACL resolution. The adapter deliberately exposes no write methods.
    """

    def __init__(
        self,
        base_url: str,
        token: str = "",
        username: str = "",
        password: str = "",
    ):
        self.base_url = base_url.rstrip("/")
        headers = {"Accept": "application/json"}
        auth = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif username or password:
            auth = (username, password)
        self.client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            auth=auth,
            timeout=20,
            follow_redirects=False,
        )

    def incident(self, number: str) -> dict:
        response = self.client.get(
            "/api/now/table/incident",
            params={
                "sysparm_query": f"number={number}",
                "sysparm_limit": "1",
                "sysparm_display_value": "true",
                "sysparm_fields": (
                    "sys_id,number,short_description,description,close_notes,"
                    "cause,problem_id,service_offering,business_service,cmdb_ci,"
                    "assignment_group,assigned_to,priority,state,opened_at,closed_at,sys_updated_on"
                ),
            },
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("result", [])
        if not results:
            raise KeyError(f"ServiceNow incident not found: {number}")
        return results[0]
