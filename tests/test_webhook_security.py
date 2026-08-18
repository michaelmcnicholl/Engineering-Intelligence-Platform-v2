import base64
import hashlib
import hmac
import time

from engineering_intelligence.security.webhooks import verify_gitlab_signature


def test_gitlab_standard_webhook_signature():
    raw_key = b"signing-secret"
    token = "whsec_" + base64.b64encode(raw_key).decode()
    message_id = "evt-1"
    timestamp = str(int(time.time()))
    body = b'{"object_kind":"push"}'
    message = message_id.encode() + b"." + timestamp.encode() + b"." + body
    signature = "v1," + base64.b64encode(hmac.new(raw_key, message, hashlib.sha256).digest()).decode()
    assert verify_gitlab_signature(token, message_id, timestamp, body, signature, 300)
