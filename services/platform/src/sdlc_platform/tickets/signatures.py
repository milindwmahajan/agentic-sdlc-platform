import hashlib
import hmac
import os
import time


class SignatureError(ValueError):
    pass


def verify(provider, raw, headers):
    secret = os.environ.get(f"TICKET_{provider.upper()}_WEBHOOK_SECRET", "")
    if not secret:
        raise SignatureError("Webhook authentication is not configured")
    header, prefix = {
        "github": ("x-hub-signature-256", "sha256="),
        "linear": ("linear-signature", ""),
        "jira": ("x-hub-signature", "sha256="),
    }[provider]
    expected = prefix + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, headers.get(header, "")):
        raise SignatureError("Invalid webhook signature")


def validate_linear_timestamp(payload):
    timestamp = payload.get("webhookTimestamp")
    if not isinstance(timestamp, (int, float)) or abs(time.time() * 1000 - timestamp) > 60000:
        raise SignatureError("Expired or missing Linear webhook timestamp")
