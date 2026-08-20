"""Inbound Haravan webhook — a latency optimisation, never the source of truth.

Step 1c of the plan could not be completed: Haravan's webhook management API
answers 404 for this account, so the real topic names are still unverified
(see plans/reports/verify-260820-1442-haravan-embedding-baseline.md).

This endpoint is therefore built to not care. It reads `X-Haravan-Topic` for the
log line only, and its entire response to any product-ish event is "run an
incremental sync". That is idempotent, so a duplicate delivery, an unknown topic
or a replayed event all cost one cheap sync rather than corrupting anything —
which is also why dedup here is a best-effort Redis key and not a database table.

Cron pull remains the primary path. `config.sync.webhook_enabled` defaults to
false, and with it off this endpoint accepts and discards.
"""

import hashlib
import hmac
import logging

from fastapi import APIRouter, Header, Request, status

from src.app.settings import get_settings
from src.catalog.models import SYNC_MODE_INCREMENTAL
from src.config.resolver import get_config_or_default
from src.core.db import SessionFactory
from src.core.redis_client import get_redis

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webhooks/haravan", tags=["webhooks"])

# Long enough to swallow a provider's retry burst, short enough not to hoard keys.
DEDUP_TTL_SECONDS = 900


def verify_signature(raw_body: bytes, provided: str | None, secret: str) -> bool:
    """Shopify-style HMAC-SHA256 over the raw body, base64 in the header.

    Compared with `compare_digest`: a plain `==` leaks the correct prefix through
    timing, which is enough to forge a signature given patience.
    """
    if not secret or not provided:
        return False
    import base64

    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode()
    return hmac.compare_digest(expected, provided.strip())


async def _seen_before(event_id: str) -> bool:
    """Best-effort dedup. A Redis outage degrades to "sync twice", which is safe."""
    if not event_id:
        return False
    try:
        stored = await get_redis().set(
            f"haravan:webhook:{event_id}", "1", ex=DEDUP_TTL_SECONDS, nx=True
        )
        return not stored
    except Exception as exc:
        logger.warning("haravan_webhook_dedup_unavailable", extra={"error": str(exc)})
        return False


@router.post("", status_code=status.HTTP_200_OK)
async def receive_haravan_webhook(
    request: Request,
    x_haravan_hmac_sha256: str | None = Header(default=None),
    x_haravan_topic: str | None = Header(default=None),
    x_haravan_webhook_id: str | None = Header(default=None),
) -> dict[str, str]:
    """Always answers 200.

    A 4xx makes Haravan retry, and there is nothing on our side a retry would
    fix: an unsigned or unwanted event is unwanted on the second delivery too.
    The outcome is reported in the body and in the log instead.
    """
    raw_body = await request.body()
    settings = get_settings()

    if not verify_signature(raw_body, x_haravan_hmac_sha256, settings.haravan_webhook_secret):
        logger.warning("haravan_webhook_bad_signature", extra={"topic": x_haravan_topic})
        return {"status": "ignored", "reason": "invalid_signature"}

    async with SessionFactory() as session:
        config = await get_config_or_default(session)
    if not config.sync.webhook_enabled:
        return {"status": "ignored", "reason": "webhook_disabled"}

    event_id = x_haravan_webhook_id or hashlib.sha256(raw_body).hexdigest()
    if await _seen_before(event_id):
        return {"status": "ignored", "reason": "duplicate"}

    from src.worker.tasks.sync_catalog import sync_catalog_now

    await sync_catalog_now.kiq(mode=SYNC_MODE_INCREMENTAL)
    logger.info("haravan_webhook_accepted", extra={"topic": x_haravan_topic, "event": event_id})
    return {"status": "accepted"}
