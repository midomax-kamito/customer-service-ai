"""SePay webhook endpoint plus the manual-recovery endpoint behind it.

The handler is deliberately thin: authenticate, parse, delegate to
`sepay_webhook.process_payload`, answer. All the reconciliation logic lives in
that module so it can be tested — and driven by
`scripts/simulate-sepay-webhook.py` — without an HTTP server or a SePay account.

Status-code contract, which is not the usual REST one:

* **401** on bad auth, and NOTHING is written. Recording unauthenticated
  callbacks would turn the audit log into a place anyone can write to.
* **400** on an unparseable body. SePay will retry; if the body is genuinely
  malformed the retries fail identically and a human looks at the log.
* **200 for every outcome we understood**, including "unmatched" and "duplicate".
  A non-2xx here makes SePay retry 7 times over 5 hours for a transfer we already
  have on file.
* **500** only on an unexpected failure, where a retry genuinely might work.

The body must be `{"success": true}`; SePay does not treat a bare 200 as
delivered.
"""

import logging

from fastapi import APIRouter, Header, Request, Response, status
from pydantic import ValidationError

from src.app.settings import get_settings
from src.auth.dependencies import RequireAdmin, SessionDep
from src.config.resolver import get_config_or_default
from src.core.db import SessionFactory
from src.payments import sepay_webhook
from src.payments.schemas import ManualPaymentInput, SepayWebhookPayload
from src.payments.webhook_auth import VERDICT_OK, verify_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["payments"])


@router.post("/webhooks/sepay")
async def sepay_callback(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    x_signature: str | None = Header(default=None),
) -> dict:
    raw_body = await request.body()
    settings = get_settings()

    async with SessionFactory() as session:
        config = await get_config_or_default(session)

        verdict = verify_request(
            mode=config.payment.webhook_auth_mode,
            body=raw_body,
            authorization=authorization,
            signature=x_signature,
            secret=settings.sepay_webhook_secret,
        )
        if verdict != VERDICT_OK:
            # No audit row on purpose — see the module docstring.
            logger.warning("sepay_webhook_rejected", extra={"verdict": verdict})
            response.status_code = status.HTTP_401_UNAUTHORIZED
            return {"success": False, "error": "unauthorized"}

        try:
            payload = SepayWebhookPayload.model_validate_json(raw_body)
        except ValidationError as exc:
            logger.warning(
                "sepay_webhook_invalid_payload",
                extra={
                    "errors": exc.error_count(),
                    "body": raw_body[:300].decode(errors="replace"),
                },
            )
            response.status_code = status.HTTP_400_BAD_REQUEST
            return {"success": False, "error": "invalid_payload"}

        try:
            outcome = await sepay_webhook.process_payload(session, config, payload)
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("sepay_webhook_failed", extra={"sepay_transaction_id": payload.id})
            response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
            return {"success": False, "error": "internal"}

    if outcome.order_paid and outcome.order_code:
        await _enqueue_haravan_push(outcome.order_code)
    if outcome.alert:
        logger.error("sepay_alert", extra={"alert": outcome.alert, "status": outcome.status})

    return outcome.response_body


async def _enqueue_haravan_push(order_code: str) -> None:
    """Queue the push AFTER the commit, never inside the handler's own work.

    Haravan is a network call and this endpoint has a 30-second budget it must
    never approach. A failed enqueue is logged, not raised: the retry cron sweeps
    up orders whose push never started.
    """
    try:
        from src.worker.tasks.push_order_to_haravan import push_order_to_haravan

        await push_order_to_haravan.kiq(order_code)
    except Exception:  # noqa: BLE001
        logger.exception("haravan_push_enqueue_failed", extra={"order_code": order_code})


@router.post("/admin/payments/manual-record")
async def manual_record(
    data: ManualPaymentInput, session: SessionDep, _admin: RequireAdmin
) -> dict:
    """H9: record a transfer SePay never managed to deliver.

    Admin-only, and it writes a `payment_transaction` row exactly like the
    webhook does — with `source='manual'` and the admin's email — so the audit
    trail stays complete rather than having an order that became paid by magic.
    """
    from src.payments.manual_record import record_manual_payment

    config = await get_config_or_default(session)
    result = await record_manual_payment(
        session, config, data, recorded_by=_admin.email
    )
    await session.commit()
    return result
