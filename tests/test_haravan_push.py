"""Pushing an order to Haravan, with the real API mocked.

The payload assertions pin the four discoveries from creating real orders on the
live store on 2026-08-21. Each one, if it regresses, produces an order Haravan
accepts and the shop cannot deliver — no error, no warning.
"""

import httpx
import pytest
import respx

from src.orders.haravan_push import (
    HaravanPushError,
    build_order_payload,
    placeholder_email,
    push_order,
)
from src.orders.models import OrderItem
from tests.factories import build_config


class FakeOrder:
    def __init__(self, **kwargs):
        self.order_code = kwargs.get("order_code", "DH-7K3M9QX2ZP")
        self.customer_name = kwargs.get("customer_name", "Trần Thị Lan")
        self.customer_phone = kwargs.get("customer_phone", "0912345678")
        self.address = kwargs.get("address", "12 Nguyễn Huệ, Quận 1, TP.HCM")
        self.note = kwargs.get("note")
        self.paid_at = kwargs.get("paid_at")


def items():
    return [OrderItem(variant_id=1, quantity=2, unit_price=500_000, product_title="Giày")]


ORDERS_URL = "https://apis.haravan.com/com/orders.json"


# --- payload shape ------------------------------------------------------------


def test_email_is_always_present():
    """Without it Haravan silently discards the name, phone AND address."""
    payload = build_order_payload(FakeOrder(), items(), {1: 111})["order"]
    assert payload["email"] == placeholder_email("0912345678")
    assert payload["customer"]["email"] == payload["email"]
    # RFC-reserved TLD: this address can never reach a real mailbox.
    assert payload["email"].endswith(".invalid")


def test_both_address_objects_are_sent():
    """Sending only billing_address loses both."""
    payload = build_order_payload(FakeOrder(), items(), {1: 111})["order"]
    assert payload["billing_address"]["address1"] == "12 Nguyễn Huệ, Quận 1, TP.HCM"
    assert payload["shipping_address"]["address1"] == payload["billing_address"]["address1"]
    assert payload["shipping_address"]["phone"] == "0912345678"


def test_the_whole_name_goes_in_last_name():
    """Haravan renders `name` as "{last_name} {first_name}" and ignores ours."""
    payload = build_order_payload(FakeOrder(), items(), {1: 111})["order"]
    assert payload["customer"]["last_name"] == "Trần Thị Lan"
    assert payload["customer"]["first_name"] == ""


def test_no_price_is_ever_sent():
    """Haravan reads the price off `variant_id`; ours must not travel outward."""
    payload = build_order_payload(FakeOrder(), items(), {1: 111})["order"]
    line = payload["line_items"][0]
    assert line == {"variant_id": 111, "quantity": 2}
    assert "price" not in line


def test_the_order_code_is_in_the_note_for_staff():
    payload = build_order_payload(FakeOrder(), items(), {1: 111})["order"]
    assert "DH-7K3M9QX2ZP" in payload["note"]


def test_paid_orders_are_marked_paid():
    from src.core.time_utils import utc_now

    unpaid = build_order_payload(FakeOrder(), items(), {1: 111})["order"]
    paid = build_order_payload(FakeOrder(paid_at=utc_now()), items(), {1: 111})["order"]
    assert unpaid["financial_status"] == "pending"
    assert paid["financial_status"] == "paid"


def test_a_variant_without_a_haravan_id_fails_before_the_call():
    with pytest.raises(HaravanPushError) as exc:
        build_order_payload(FakeOrder(), items(), {})
    assert exc.value.retryable is False


# --- HTTP behaviour -----------------------------------------------------------


@respx.mock
async def test_success_returns_the_haravan_id(monkeypatch):
    monkeypatch.setenv("HARAVAN_ACCESS_TOKEN", "token")
    from src.app.settings import get_settings

    get_settings.cache_clear()

    respx.post(ORDERS_URL).mock(
        return_value=httpx.Response(200, json={"order": {"id": 1834092140}})
    )
    result = await push_order({"order": {}}, build_config())
    assert result == 1834092140


@respx.mock
async def test_rate_limit_is_retryable(monkeypatch):
    monkeypatch.setenv("HARAVAN_ACCESS_TOKEN", "token")
    from src.app.settings import get_settings

    get_settings.cache_clear()

    respx.post(ORDERS_URL).mock(return_value=httpx.Response(429))
    with pytest.raises(HaravanPushError) as exc:
        await push_order({"order": {}}, build_config())
    assert exc.value.retryable is True


@respx.mock
async def test_server_error_is_retryable(monkeypatch):
    monkeypatch.setenv("HARAVAN_ACCESS_TOKEN", "token")
    from src.app.settings import get_settings

    get_settings.cache_clear()

    respx.post(ORDERS_URL).mock(return_value=httpx.Response(503))
    with pytest.raises(HaravanPushError) as exc:
        await push_order({"order": {}}, build_config())
    assert exc.value.retryable is True


@respx.mock
async def test_a_rejected_payload_is_not_retryable(monkeypatch):
    """422 means the payload is wrong; retrying it forever helps nobody."""
    monkeypatch.setenv("HARAVAN_ACCESS_TOKEN", "token")
    from src.app.settings import get_settings

    get_settings.cache_clear()

    respx.post(ORDERS_URL).mock(
        return_value=httpx.Response(422, json={"errors": "variant not found"})
    )
    with pytest.raises(HaravanPushError) as exc:
        await push_order({"order": {}}, build_config())
    assert exc.value.retryable is False


@respx.mock
async def test_a_2xx_without_an_id_is_a_failure(monkeypatch):
    monkeypatch.setenv("HARAVAN_ACCESS_TOKEN", "token")
    from src.app.settings import get_settings

    get_settings.cache_clear()

    respx.post(ORDERS_URL).mock(return_value=httpx.Response(200, json={"order": {}}))
    with pytest.raises(HaravanPushError):
        await push_order({"order": {}}, build_config())


async def test_missing_token_fails_before_any_network_call(monkeypatch):
    monkeypatch.setenv("HARAVAN_ACCESS_TOKEN", "")
    from src.app.settings import get_settings

    get_settings.cache_clear()

    with pytest.raises(HaravanPushError) as exc:
        await push_order({"order": {}}, build_config())
    assert exc.value.retryable is False
    get_settings.cache_clear()
