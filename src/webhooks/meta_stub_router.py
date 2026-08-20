"""Minimal Meta webhook endpoint for dev-mode testing.

Scope note: this is the verification handshake and signature check only. There is
no agent logic behind it — inbound message handling lands in Phase 05, and the
App Review screencast is deliberately deferred until then so it shows a real use
case rather than an echo.

Meta cannot verify localhost, so this must sit behind a public HTTPS hostname
from week one (tunnel or small VPS), independent of the Phase 07 production deploy.
"""

import logging

from fastapi import APIRouter, Query, Request, Response, status

from src.app.settings import get_settings
from src.core.security import verify_hmac_sha256

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.get("/meta")
async def verify_subscription(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
    hub_challenge: str = Query("", alias="hub.challenge"),
) -> Response:
    """Subscription handshake: echo `hub.challenge` when the token matches."""
    settings = get_settings()
    expected = settings.meta_verify_token

    if hub_mode == "subscribe" and expected and hub_verify_token == expected:
        return Response(content=hub_challenge, media_type="text/plain")

    logger.warning("meta_webhook_verify_rejected", extra={"hub_mode": hub_mode})
    return Response(status_code=status.HTTP_403_FORBIDDEN)


@router.post("/meta")
async def receive_event(request: Request) -> Response:
    """Signature-checked ingest.

    A bad signature returns 403 and writes nothing — not even the payload to the
    log, since an unauthenticated caller controls its contents.
    """
    body = await request.body()
    signature = request.headers.get("x-hub-signature-256", "")

    if not verify_hmac_sha256(get_settings().meta_app_secret, body, signature):
        logger.warning("meta_webhook_bad_signature")
        return Response(status_code=status.HTTP_403_FORBIDDEN)

    # Phase 05 replaces this with dedup via `inbound_event` plus enqueue.
    logger.info("meta_webhook_received", extra={"bytes": len(body)})
    return Response(status_code=status.HTTP_200_OK)
