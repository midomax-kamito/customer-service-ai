"""Bank-transfer reconciliation, including every way it can go wrong.

Grouped by what the money did, because that is how the failures present in real
life: right amount, short amount, wrong account, wrong order, twice.
"""

import pytest
from sqlalchemy import func, select

from src.orders.models import (
    ORDER_CANCELLED,
    ORDER_EXPIRED,
    ORDER_PAID,
    ORDER_PENDING_PAYMENT,
)
from src.orders.service import CartLine, OrderDraft, create_order
from src.payments.models import (
    TX_IGNORED,
    TX_MATCHED,
    TX_PARTIAL,
    TX_UNMATCHED,
    PaymentTransaction,
)
from src.payments.schemas import SepayWebhookPayload
from src.payments.sepay_webhook import process_payload
from src.payments.webhook_auth import (
    VERDICT_NOT_CONFIGURED,
    VERDICT_OK,
    VERDICT_UNAUTHORIZED,
    verify_request,
)
from tests.factories import build_config, make_conversation, make_product

SECRET = "test-webhook-secret"


def payload(order_code="DH-7K3M9QX2ZP", amount=500_000, **overrides):
    body = {
        "id": 92704,
        "gateway": "MBBank",
        "transactionDate": "2026-08-21 09:12:33",
        "accountNumber": "0123456789",
        "subAccount": "",
        "code": "",
        "content": f"CHUYEN TIEN {order_code}",
        "transferType": "in",
        "description": "",
        "transferAmount": amount,
        "accumulated": 0,
        "referenceCode": "FT26082112345",
    }
    body.update(overrides)
    return SepayWebhookPayload.model_validate(body)


async def make_order(session, seeded, *, price=500_000, status=ORDER_PENDING_PAYMENT):
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": price, "inventory_quantity": 5}]
    )
    conversation = await make_conversation(session, seeded["channel"])
    result = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=conversation.id,
            items=[CartLine(variants[0].id, 1)],
            customer_name="Chị Lan",
            customer_phone="0912345678",
        ),
    )
    if status != ORDER_PENDING_PAYMENT:
        result.order.status = status
        await session.flush()
    return result.order


async def count_transactions(session) -> int:
    return await session.scalar(select(func.count()).select_from(PaymentTransaction)) or 0


# --- the happy path -----------------------------------------------------------


async def test_exact_amount_pays_the_order(session, seeded):
    order = await make_order(session, seeded, price=500_000)
    outcome = await process_payload(
        session, build_config(), payload(order.order_code, 500_000)
    )

    assert outcome.status == TX_MATCHED
    assert outcome.order_paid is True
    await session.refresh(order)
    assert order.status == ORDER_PAID
    assert order.paid_at is not None
    assert await count_transactions(session) == 1


async def test_overpayment_still_pays(session, seeded):
    order = await make_order(session, seeded, price=500_000)
    outcome = await process_payload(
        session, build_config(), payload(order.order_code, 600_000)
    )
    assert outcome.status == TX_MATCHED
    await session.refresh(order)
    assert order.status == ORDER_PAID


async def test_response_body_is_what_sepay_requires(session, seeded):
    order = await make_order(session, seeded)
    outcome = await process_payload(session, build_config(), payload(order.order_code))
    # SePay only treats a delivery as successful with this exact body.
    assert outcome.response_body["success"] is True


# --- idempotency --------------------------------------------------------------


async def test_the_same_callback_three_times_pays_once(session, seeded):
    """SePay retries up to 7 times over 5 hours."""
    order = await make_order(session, seeded, price=500_000)
    config = build_config()

    first = await process_payload(session, config, payload(order.order_code, 500_000))
    second = await process_payload(session, config, payload(order.order_code, 500_000))
    third = await process_payload(session, config, payload(order.order_code, 500_000))

    assert first.order_paid is True
    assert second.duplicate is True
    assert third.duplicate is True
    assert await count_transactions(session) == 1

    await session.refresh(order)
    assert order.status == ORDER_PAID


# --- the ways it goes wrong ---------------------------------------------------


async def test_underpayment_is_partial_and_leaves_the_order_alone(session, seeded):
    order = await make_order(session, seeded, price=500_000)
    outcome = await process_payload(
        session, build_config(), payload(order.order_code, 200_000)
    )

    assert outcome.status == TX_PARTIAL
    await session.refresh(order)
    assert order.status == ORDER_PENDING_PAYMENT
    assert await count_transactions(session) == 1


async def test_outgoing_transfer_is_ignored_but_recorded(session, seeded):
    outcome = await process_payload(
        session, build_config(), payload(transferType="out")
    )
    assert outcome.status == TX_IGNORED
    assert await count_transactions(session) == 1


async def test_unknown_order_code_is_unmatched_but_recorded(session, seeded):
    outcome = await process_payload(
        session, build_config(), payload("DH-ZZZZZZZZZZ", 500_000)
    )
    assert outcome.status == TX_UNMATCHED
    assert await count_transactions(session) == 1


async def test_content_without_any_code_is_unmatched_but_recorded(session, seeded):
    outcome = await process_payload(
        session, build_config(), payload(content="THANH TOAN TIEN HANG")
    )
    assert outcome.status == TX_UNMATCHED
    assert await count_transactions(session) == 1


async def test_payment_to_a_foreign_account_never_pays_an_order(session, seeded):
    """C5: money that did not land in our account cannot flip anything."""
    order = await make_order(session, seeded, price=500_000)
    outcome = await process_payload(
        session,
        build_config(),
        payload(order.order_code, 500_000, accountNumber="9999999999"),
    )

    assert outcome.status == TX_UNMATCHED
    assert outcome.alert
    await session.refresh(order)
    assert order.status == ORDER_PENDING_PAYMENT
    assert await count_transactions(session) == 1


async def test_leading_zeros_do_not_cause_a_false_mismatch(session, seeded):
    order = await make_order(session, seeded, price=500_000)
    outcome = await process_payload(
        session, build_config(), payload(order.order_code, 500_000, accountNumber="00123456789")
    )
    assert outcome.status == TX_MATCHED


async def test_payment_for_an_expired_order_alerts_instead_of_paying(session, seeded):
    """H9: the goods may already have been sold to someone else."""
    order = await make_order(session, seeded, price=500_000, status=ORDER_EXPIRED)
    outcome = await process_payload(
        session, build_config(), payload(order.order_code, 500_000)
    )

    assert outcome.status == TX_UNMATCHED
    assert outcome.alert
    await session.refresh(order)
    assert order.status == ORDER_EXPIRED
    assert await count_transactions(session) == 1


async def test_payment_for_a_cancelled_order_is_unmatched(session, seeded):
    order = await make_order(session, seeded, price=500_000, status=ORDER_CANCELLED)
    outcome = await process_payload(
        session, build_config(), payload(order.order_code, 500_000)
    )
    assert outcome.status == TX_UNMATCHED
    await session.refresh(order)
    assert order.status == ORDER_CANCELLED
    # The audit row exists even though nothing matched.
    assert await count_transactions(session) == 1


async def test_bank_that_strips_the_dash_still_matches(session, seeded):
    order = await make_order(session, seeded, price=500_000)
    stripped = order.order_code.replace("-", "")
    outcome = await process_payload(
        session, build_config(), payload(content=f"CT {stripped}", amount=500_000)
    )
    assert outcome.status == TX_MATCHED


# --- payload tolerance --------------------------------------------------------


async def test_numbers_arriving_as_strings_are_accepted(session, seeded):
    parsed = SepayWebhookPayload.model_validate(
        {"id": "92704", "transferAmount": "500000", "transferType": "in"}
    )
    assert parsed.id == 92704
    assert parsed.transferAmount == 500_000


async def test_null_text_fields_do_not_reject_a_real_transfer(session, seeded):
    parsed = SepayWebhookPayload.model_validate(
        {"id": 1, "content": None, "accountNumber": None, "transferAmount": 1}
    )
    assert parsed.content == ""
    assert parsed.accountNumber == ""


async def test_overlong_content_is_truncated_not_rejected(session, seeded):
    parsed = SepayWebhookPayload.model_validate(
        {"id": 1, "content": "x" * 5000, "transferAmount": 1}
    )
    assert len(parsed.content) == 2000


async def test_unknown_fields_are_kept_for_the_audit_row(session, seeded):
    parsed = SepayWebhookPayload.model_validate(
        {"id": 1, "transferAmount": 1, "somethingNew": "value"}
    )
    assert parsed.model_dump()["somethingNew"] == "value"


# --- authentication -----------------------------------------------------------


def test_hmac_accepts_a_correct_signature():
    import hashlib
    import hmac as hmac_mod

    body = b'{"id":1}'
    signature = hmac_mod.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert (
        verify_request(
            mode="hmac", body=body, authorization=None, signature=signature, secret=SECRET
        )
        == VERDICT_OK
    )


def test_hmac_accepts_the_algorithm_prefixed_form():
    import hashlib
    import hmac as hmac_mod

    body = b'{"id":1}'
    signature = hmac_mod.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert (
        verify_request(
            mode="hmac",
            body=body,
            authorization=None,
            signature=f"sha256={signature}",
            secret=SECRET,
        )
        == VERDICT_OK
    )


def test_hmac_rejects_a_tampered_body():
    import hashlib
    import hmac as hmac_mod

    signature = hmac_mod.new(SECRET.encode(), b'{"id":1}', hashlib.sha256).hexdigest()
    assert (
        verify_request(
            mode="hmac",
            body=b'{"id":2}',
            authorization=None,
            signature=signature,
            secret=SECRET,
        )
        == VERDICT_UNAUTHORIZED
    )


@pytest.mark.parametrize(
    "header", [None, "", "Bearer x", "Apikey", "Apikey wrong-secret"]
)
def test_api_key_rejects_everything_but_the_secret(header):
    assert (
        verify_request(
            mode="api_key", body=b"", authorization=header, signature=None, secret=SECRET
        )
        == VERDICT_UNAUTHORIZED
    )


def test_api_key_accepts_the_secret_case_insensitively_on_the_prefix():
    for header in (f"Apikey {SECRET}", f"apikey {SECRET}", f"APIKEY  {SECRET}"):
        assert (
            verify_request(
                mode="api_key", body=b"", authorization=header, signature=None, secret=SECRET
            )
            == VERDICT_OK
        )


def test_an_unconfigured_secret_rejects_everything():
    """An unconfigured deployment must never accept everything."""
    assert (
        verify_request(mode="hmac", body=b"", authorization=None, signature="x", secret="")
        == VERDICT_NOT_CONFIGURED
    )
    assert (
        verify_request(
            mode="api_key", body=b"", authorization="Apikey anything", signature=None, secret=""
        )
        == VERDICT_NOT_CONFIGURED
    )
