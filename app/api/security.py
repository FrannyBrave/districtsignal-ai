"""Request authentication.

* Webhooks: HMAC-SHA256 over "<timestamp>.<raw body>" with a shared secret (WEBHOOK_SECRET).
  Headers: X-DistrictSignal-Timestamp (unix seconds) and X-DistrictSignal-Signature ("sha256=<hex>").
  The timestamp bounds replay to WEBHOOK_MAX_SKEW_SECONDS; event_id makes redelivery idempotent.
* CRM endpoints (plan / approve / execute): X-API-Key must equal ADMIN_API_KEY.
Comparisons use hmac.compare_digest (constant time). Both features are off until their secret is set.
"""

import hashlib
import hmac
import time
from typing import Annotated

from fastapi import Header, HTTPException, Request

from app.config import get_settings


def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook(body: bytes, timestamp: str | None, signature: str | None, *, now: float | None = None) -> None:
    settings = get_settings()
    if settings.webhook_secret is None or not settings.webhook_secret.get_secret_value():
        raise HTTPException(status_code=503, detail="Webhook disabled: WEBHOOK_SECRET is not set.")
    if not timestamp or not signature:
        raise HTTPException(status_code=401, detail="Missing signature headers.")
    try:
        sent_at = int(timestamp)
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid timestamp header.") from None
    if abs((now or time.time()) - sent_at) > settings.webhook_max_skew_seconds:
        raise HTTPException(status_code=401, detail="Timestamp outside the allowed window (possible replay).")
    expected = sign(settings.webhook_secret.get_secret_value(), timestamp, body)
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="Invalid signature.")


def require_admin_key(request: Request, x_api_key: Annotated[str | None, Header()] = None) -> None:
    settings = get_settings()
    if settings.demo_mode and request.method == "GET":
        return  # demo: reads of the recorded snapshot are public; every write is blocked by middleware
    configured = settings.admin_api_key
    if configured is None or not configured.get_secret_value():
        raise HTTPException(status_code=503, detail="CRM endpoints disabled: ADMIN_API_KEY is not set.")
    if not x_api_key or not hmac.compare_digest(x_api_key, configured.get_secret_value()):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key.")
