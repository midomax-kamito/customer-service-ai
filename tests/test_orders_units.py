"""Pure units: order codes, phone numbers, QR building, cost arithmetic.

No database, no network. These are the pieces where a subtle mistake is silent —
a code that fails to parse loses a payment, a phone number "helpfully" corrected
delivers a parcel to a stranger.
"""

from decimal import Decimal

import pytest

from src.agent.llm.usage_recorder import MissingPriceError, TurnUsage, compute_cost
from src.core.id_generator import ALPHABET
from src.orders.order_code import build_transfer_content, parse_order_code
from src.orders.phone import InvalidPhoneError, mask_phone, normalise_vn_phone
from src.payments.vietqr import PaymentNotConfiguredError, build_payment_qr
from tests.factories import build_config


class FakeOrder:
    def __init__(self, total_amount=850_000, code="DH-7K3M9QX2ZP", status="pending_payment"):
        self.total_amount = total_amount
        self.order_code = code
        self.status = status


# --- order code ---------------------------------------------------------------


def test_alphabet_excludes_ambiguous_letters():
    """I/L/O/U are absent so a customer reading a code aloud cannot mistype it."""
    for letter in "ILOU":
        assert letter not in ALPHABET


def test_parse_finds_code_inside_bank_noise():
    config = build_config()
    content = "CHUYEN TIEN DH-7K3M9QX2ZP GD 123456 NGAY 21/08"
    assert parse_order_code(content, config) == "DH-7K3M9QX2ZP"


def test_parse_survives_stripped_punctuation():
    """Several Vietnamese banks strip the dash out of the transfer description."""
    config = build_config()
    assert parse_order_code("CT DH7K3M9QX2ZP", config) == "DH-7K3M9QX2ZP"


def test_parse_is_case_insensitive_and_canonicalises():
    config = build_config()
    assert parse_order_code("ct dh-7k3m9qx2zp", config) == "DH-7K3M9QX2ZP"


def test_parse_returns_none_without_a_code():
    config = build_config()
    assert parse_order_code("THANH TOAN TIEN HANG", config) is None
    assert parse_order_code(None, config) is None
    # Too short to be a code of the configured length.
    assert parse_order_code("DH-7K3M9", config) is None


def test_transfer_content_uses_configured_template():
    config = build_config()
    config.payment.transfer_content_template = "TT {order_code}"
    assert build_transfer_content("DH-ABC", config) == "TT DH-ABC"


# --- phone --------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "0912345678",
        "+84912345678",
        "0084912345678",
        "84912345678",
        "091 234 5678",
        "091.234.5678",
        "091-234-5678",
        "(091) 234 5678",
    ],
)
def test_accepts_every_way_a_person_writes_a_valid_number(raw):
    assert normalise_vn_phone(raw) == "0912345678"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        None,
        "091234567",  # nine digits
        "09123456789",  # eleven digits
        "0212345678",  # landline, cannot receive the delivery call
        "abc",
        "0912345a78",
    ],
)
def test_rejects_rather_than_repairs(raw):
    with pytest.raises(InvalidPhoneError):
        normalise_vn_phone(raw)


def test_mask_keeps_logs_clean():
    assert mask_phone("0912345678") == "0912***678"


# --- VietQR -------------------------------------------------------------------


def test_qr_amount_comes_from_the_order():
    config = build_config()
    qr = build_payment_qr(FakeOrder(total_amount=850_000), config)
    assert "amount=850000" in qr.qr_image_url
    assert qr.amount == 850_000
    assert "acc=0123456789" in qr.qr_image_url
    assert "bank=MBBank" in qr.qr_image_url
    # Verified 2026-08-21: only `compact` and `qronly` are honoured by SePay.
    assert "template=compact" in qr.qr_image_url


def test_qr_refuses_when_payment_is_not_configured():
    config = build_config()
    config.payment.account_number = ""
    with pytest.raises(PaymentNotConfiguredError):
        build_payment_qr(FakeOrder(), config)


def test_qr_refuses_a_zero_total():
    with pytest.raises(PaymentNotConfiguredError):
        build_payment_qr(FakeOrder(total_amount=0), build_config())


def test_qr_flags_an_already_paid_order():
    qr = build_payment_qr(FakeOrder(status="paid"), build_config())
    assert qr.already_paid is True


# --- cost ---------------------------------------------------------------------


def test_cost_uses_the_cached_rate_for_cached_tokens():
    """Cached input is billed at its own rate and not double-counted."""
    config = build_config()
    usage = TurnUsage(model=config.llm.model, tokens_in=1000, tokens_out=500, cached_tokens=800)
    usd, vnd, snapshot = compute_cost(usage, config)

    # 200 full-price in @ $1/M + 800 cached @ $0.1/M + 500 out @ $2/M
    expected = (Decimal(200) * 1 + Decimal(800) * Decimal("0.1") + Decimal(500) * 2) / Decimal(
        1_000_000
    )
    assert usd == expected
    assert vnd == usd * Decimal(str(config.pricing.usd_to_vnd))
    assert snapshot["input_per_1m_usd"] == 1.0


def test_missing_price_fails_loudly():
    """H12: costing an unpriced model at zero produces a dashboard that lies."""
    config = build_config()
    usage = TurnUsage(model="some-unpriced-model", tokens_in=10, tokens_out=10)
    with pytest.raises(MissingPriceError):
        compute_cost(usage, config)
