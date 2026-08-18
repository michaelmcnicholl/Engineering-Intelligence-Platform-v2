from __future__ import annotations

import hashlib
import hmac
import json
import ssl
import time
import urllib.error
import urllib.request


class PublishError(RuntimeError):
    pass


def publish(
    endpoint: str,
    payload: bytes,
    *,
    token: str = "",
    hmac_key_id: str = "",
    hmac_secret: str = "",
    timeout: int = 60,
    attempts: int = 3,
) -> dict:
    url = endpoint.rstrip("/") + "/v1/repository-snapshots"
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/gzip",
            "Content-Encoding": "gzip",
            "X-Context-Timestamp": timestamp,
            "User-Agent": "engineering-intelligence-scanner/1.0",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if hmac_key_id and hmac_secret:
            digest = hmac.new(
                hmac_secret.encode("utf-8"),
                timestamp.encode("ascii") + b"." + payload,
                hashlib.sha256,
            ).hexdigest()
            headers["X-Context-Key-Id"] = hmac_key_id
            headers["X-Context-Signature"] = f"sha256={digest}"
        request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=ssl.create_default_context()) as response:
                body = response.read().decode("utf-8")
                return json.loads(body) if body else {"status": response.status}
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(2 ** (attempt - 1))
    raise PublishError(f"Unable to publish repository snapshot: {last_error}")
