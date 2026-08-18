import hashlib
import hmac
import json
import time

from engineering_intelligence.security.scanner import verify_scanner_signature


def test_scanner_hmac_signature():
    payload = b"payload"
    timestamp = str(int(time.time()))
    secret = "scanner-secret"
    signature = hmac.new(
        secret.encode(), timestamp.encode() + b"." + payload, hashlib.sha256
    ).hexdigest()
    assert verify_scanner_signature(
        payload,
        timestamp=timestamp,
        key_id="key-1",
        signature=f"sha256={signature}",
        keys_json=json.dumps({"key-1": secret}),
        max_age_seconds=300,
    )
