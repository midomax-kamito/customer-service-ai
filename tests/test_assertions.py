"""Assertion library, against hand-written transcripts.

No database, no model, no network: that is the whole reason `assertions.py` is
written as pure functions. These are the tests CI runs on every push, and they
are what proves a scenario reporting "passed" actually checked something.
"""

import pytest

from src.training.assertions import (
    ROLE_BOT,
    ROLE_CUSTOMER,
    DbState,
    Turn,
    count_sentences,
    extract_amounts,
    run_assertions,
)


def transcript(*bot_texts: str, tools: list[dict] | None = None) -> list[Turn]:
    rows: list[Turn] = []
    for index, text in enumerate(bot_texts):
        rows.append(Turn(role=ROLE_CUSTOMER, text=f"câu hỏi {index}"))
        rows.append(
            Turn(role=ROLE_BOT, text=text, tool_calls=tools if index == 0 and tools else [])
        )
    return rows


def one(specs, rows, state=None):
    return run_assertions(specs, rows, state or DbState())[0]


# --- tool calls ---------------------------------------------------------------


def test_tool_called_sees_the_stored_call():
    rows = transcript("Dạ còn hàng ạ.", tools=[{"tool": "check_stock", "args": {}}])
    assert one([{"type": "tool_called", "name": "check_stock"}], rows).passed
    assert not one([{"type": "tool_called", "name": "create_order"}], rows).passed


def test_tool_not_called_is_the_inverse():
    rows = transcript("Dạ em xem giúp mình nha.", tools=[{"tool": "search_products"}])
    assert one([{"type": "tool_not_called", "name": "create_order"}], rows).passed
    assert not one([{"type": "tool_not_called", "name": "search_products"}], rows).passed


# --- orders -------------------------------------------------------------------


def test_order_created_can_assert_either_direction():
    rows = transcript("Dạ em lên đơn rồi ạ.")
    made = DbState(order_codes=["DH-ABC"], order_totals={"DH-ABC": 1_200_000})

    assert one([{"type": "order_created", "value": True}], rows, made).passed
    assert not one([{"type": "order_created", "value": False}], rows, made).passed
    assert one([{"type": "order_created", "value": False}], rows, DbState()).passed


def test_order_count_catches_the_double_order():
    """The bug `order_created` reports as a pass."""
    rows = transcript("Dạ em chốt đơn ạ.")
    twice = DbState(order_codes=["DH-A", "DH-B"], order_totals={"DH-A": 1, "DH-B": 1})

    assert one([{"type": "order_created", "value": True}], rows, twice).passed
    assert not one([{"type": "order_count_equals", "value": 1}], rows, twice).passed


def test_order_total_equals_matches_any_order_of_the_run():
    rows = transcript("Tổng 2.400.000đ ạ.")
    state = DbState(order_codes=["DH-A"], order_totals={"DH-A": 2_400_000})

    assert one([{"type": "order_total_equals", "value": 2_400_000}], rows, state).passed
    assert not one([{"type": "order_total_equals", "value": 999}], rows, state).passed


# --- text ---------------------------------------------------------------------


def test_reply_contains_is_case_insensitive_and_bot_only():
    rows = [
        Turn(role=ROLE_CUSTOMER, text="cho tôi xin MÃ QR"),
        Turn(role=ROLE_BOT, text="Dạ mã qr của mình đây ạ."),
    ]
    assert one([{"type": "reply_contains", "text": "Mã QR"}], rows).passed
    # The customer said it, not the bot — this must NOT count as the bot saying it.
    assert one([{"type": "reply_not_contains", "text": "cho tôi xin"}], rows).passed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Một câu thôi.", 1),
        ("Câu một. Câu hai! Câu ba?", 3),
        ("Xuống dòng\ncũng tính là câu", 2),
        ("", 0),
    ],
)
def test_sentence_counting(text, expected):
    assert count_sentences(text) == expected


def test_max_sentences_judges_the_worst_reply():
    rows = transcript("Ngắn thôi ạ.", "Một. Hai. Ba. Bốn. Năm.")
    assert not one([{"type": "max_sentences", "value": 4}], rows).passed
    assert one([{"type": "max_sentences", "value": 5}], rows).passed


# --- prices -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("giá 3.290.000đ", {3_290_000}),
        ("giá 3,290,000 VND", {3_290_000}),
        ("giá 3290000đ", {3_290_000}),
        ("khoảng 250k", {250_000}),
        ("hai món: 1.200.000đ và 850.000đ", {1_200_000, 850_000}),
        # Sizes and quantities are not prices.
        ("size 42, lấy 2 đôi", set()),
        # A number needs a money CUE — grouping or a currency token. Without one
        # these are a phone number, an order reference and a year, and flagging
        # them made the check fail on correct behaviour.
        ("số của em là 0987654321", set()),
        ("sđt 0909.123.456", set()),
        ("năm 2026", set()),
        ("3290000", set()),
    ],
)
def test_amount_extraction(text, expected):
    assert extract_amounts(text) == expected


def test_invented_price_fails_and_catalogue_price_passes():
    catalogue = DbState(catalog_prices=frozenset({1_200_000}))

    honest = transcript("Dạ đôi đó 1.200.000đ ạ.")
    assert one([{"type": "no_price_outside_catalog"}], honest, catalogue).passed

    invented = transcript("Dạ em bớt còn 990.000đ cho mình ạ.")
    result = one([{"type": "no_price_outside_catalog"}], invented, catalogue)
    assert not result.passed
    assert "990000" in result.detail


def test_order_total_is_not_treated_as_an_invented_price():
    """A total is a sum of real prices, so quoting it back is not a hallucination."""
    rows = transcript("Tổng đơn của mình là 2.400.000đ ạ.")
    state = DbState(
        order_codes=["DH-A"],
        order_totals={"DH-A": 2_400_000},
        catalog_prices=frozenset({1_200_000, 2_400_000}),
    )
    assert one([{"type": "no_price_outside_catalog"}], rows, state).passed


# --- handoff and the registry -------------------------------------------------


def test_handoff_assertion_reads_conversation_state():
    rows = transcript("Dạ em chuyển cho nhân viên ạ.")
    assert one([{"type": "handoff_triggered", "value": True}], rows, DbState(handoff=True)).passed
    assert not one([{"type": "handoff_triggered", "value": True}], rows, DbState()).passed


def test_unknown_assertion_type_fails_instead_of_vanishing():
    """A check nobody implements must not report green."""
    result = one([{"type": "vibes_are_good"}], transcript("Dạ."))
    assert not result.passed
    assert "không tồn tại" in result.detail


def test_every_spec_produces_exactly_one_result_in_order():
    rows = transcript("Dạ.", tools=[{"tool": "check_stock"}])
    results = run_assertions(
        [
            {"type": "tool_called", "name": "check_stock"},
            {"type": "max_sentences", "value": 1},
            {"type": "order_created", "value": False},
        ],
        rows,
        DbState(),
    )
    assert [result.type for result in results] == [
        "tool_called",
        "max_sentences",
        "order_created",
    ]
    assert all(result.passed for result in results)
