"""`/api/webhooks/meta` — the real handler.

Meta's contract is unforgiving and shapes every decision here:

* **200 within 5 seconds.** Fifteen minutes of failures earns a developer alert;
  an hour earns an automatic unsubscribe, which takes the shop's Messenger
  offline until someone notices. So this endpoint does four cheap things — verify,
  parse, write, enqueue — and nothing else. No LLM call, no provider round trip.
* **200 even when WE are broken.** An internal error returns 200 with a loud
  ERROR log, because the alternative is Meta retrying for an hour and then
  removing the subscription. The event is not lost: `retry_unanswered` sweeps for
  customer messages that never got an answer.
* **403 when the signature is wrong**, and nothing written, not even a log of the
  body — an unauthenticated caller controls its contents.

Replaces the Phase 01 stub, which verified the handshake and the signature and
then dropped the payload on the floor.
"""

import json
import logging

from fastapi import APIRouter, Query, Request, Response, status

from src.channels.base_adapter import ACTIONABLE_KINDS, KIND_UNSUPPORTED, NormalizedMessage
from src.channels.meta import inbound_service
from src.channels.meta.parser import parse_payload
from src.channels.meta.signature import SIGNATURE_HEADER, verify_challenge, verify_meta_signature
from src.core.db import SessionFactory

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

# Kinds that produce a `message` row. Echo, delivery and read receipts are
# counted and dropped: replying to our own echo is an infinite, billable loop.
INGESTABLE_KINDS = ACTIONABLE_KINDS | {KIND_UNSUPPORTED}


@router.get("/meta")
async def verify_subscription(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
    hub_challenge: str = Query("", alias="hub.challenge"),
) -> Response:
    """Subscription handshake: echo `hub.challenge` when the token matches."""
    if verify_challenge(hub_mode, hub_verify_token):
        return Response(content=hub_challenge, media_type="text/plain")

    logger.warning("meta_webhook_verify_rejected", extra={"hub_mode": hub_mode})
    return Response(status_code=status.HTTP_403_FORBIDDEN)


@router.post("/meta")
async def receive_event(request: Request) -> Response:
    # The RAW body, before FastAPI parses anything: a re-serialised payload has
    # different bytes and would never match the signature.
    body = await request.body()

    if not verify_meta_signature(body, request.headers.get(SIGNATURE_HEADER, "")):
        logger.warning("meta_webhook_bad_signature")
        return Response(status_code=status.HTTP_403_FORBIDDEN)

    try:
        await _handle(body)
    except Exception:  # noqa: BLE001
        # Deliberately swallowed. See the module docstring: a 500 here costs the
        # subscription, and the recovery cron is what makes that safe.
        logger.exception("meta_webhook_handler_failed", extra={"bytes": len(body)})

    return Response(status_code=status.HTTP_200_OK)


async def _handle(body: bytes) -> None:
    payload = json.loads(body)
    if not isinstance(payload, dict):
        logger.warning("meta_webhook_payload_not_object")
        return

    events = parse_payload(payload)
    raw_hash = inbound_service.payload_hash(body)
    dropped: dict[str, int] = {}
    to_enqueue = []

    for event in events:
        if event.kind not in INGESTABLE_KINDS:
            dropped[event.kind] = dropped.get(event.kind, 0) + 1
            continue
        outcome = await _ingest_one(event, raw_hash)
        if outcome is not None:
            to_enqueue.append(outcome)

    if dropped:
        # Counted, not silent: "the bot answered twice" and "the bot answered
        # itself" both start with an echo that nobody logged.
        logger.info("meta_webhook_events_dropped", extra={"kinds": dropped})

    # AFTER commit, never before — the worker is a different process and cannot
    # see an uncommitted row.
    for outcome in to_enqueue:
        await _enqueue(outcome)


async def _ingest_one(
    event: NormalizedMessage, raw_hash: str
) -> inbound_service.IngestOutcome | None:
    """One event, one transaction. A failure on one must not lose the others."""
    async with SessionFactory() as session:
        try:
            outcome = await inbound_service.ingest_event(session, event, raw_hash=raw_hash)
        except Exception:  # noqa: BLE001
            logger.exception("meta_webhook_ingest_failed", extra={"kind": event.kind})
            return None
    return outcome if outcome.accepted else None


async def _enqueue(outcome: inbound_service.IngestOutcome) -> None:
    """Hand the turn to the worker.

    Imported lazily so that importing the webhook router does not drag Redis into
    the web process at module load. A failed enqueue is logged and swallowed: the
    rows are committed, and `retry_unanswered` will pick the message up.
    """
    try:
        from src.worker.tasks.process_inbound_message import process_inbound_message

        await process_inbound_message.kiq(
            str(outcome.conversation_id),
            outcome.message_id,
            outcome.is_unsupported,
        )
    except Exception:  # noqa: BLE001
        logger.exception(
            "meta_webhook_enqueue_failed",
            extra={"conversation_id": str(outcome.conversation_id)},
        )
