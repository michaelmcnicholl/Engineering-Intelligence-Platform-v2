from __future__ import annotations

import hashlib
import hmac
import json
import time


def configured_keys(value: str) -> dict[str, str]:
    try:
        result = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return {str(key): str(secret) for key, secret in result.items()} if isinstance(result, dict) else {}


def verify_scanner_signature(
    payload: bytes,
    *,
    timestamp: str,
    key_id: str,
    signature: str,
    keys_json: str,
    max_age_seconds: int,
) -> bool:
    try:
        sent_at = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(int(time.time()) - sent_at) > max_age_seconds:
        return False
    secret = configured_keys(keys_json).get(key_id)
    if not secret:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        timestamp.encode("ascii") + b"." + payload,
        hashlib.sha256,
    ).hexdigest()
    supplied = signature.removeprefix("sha256=")
    return hmac.compare_digest(expected, supplied)
