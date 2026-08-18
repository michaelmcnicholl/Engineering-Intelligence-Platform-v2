from __future__ import annotations

import base64
import hashlib
import hmac
import time


def verify_gitlab_signature(
    signing_token: str,
    message_id: str,
    timestamp: str,
    body: bytes,
    received_signatures: str,
    max_age_seconds: int,
) -> bool:
    try:
        event_time = int(timestamp)
    except ValueError:
        return False
    if abs(int(time.time()) - event_time) > max_age_seconds:
        return False
    try:
        raw_key = base64.b64decode(signing_token.removeprefix("whsec_"), validate=True)
    except Exception:
        return False
    message = message_id.encode() + b"." + timestamp.encode() + b"." + body
    digest = hmac.new(raw_key, message, hashlib.sha256).digest()
    expected = "v1," + base64.b64encode(digest).decode()
    return any(hmac.compare_digest(expected, signature) for signature in received_signatures.split())
