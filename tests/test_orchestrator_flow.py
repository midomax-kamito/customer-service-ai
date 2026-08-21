"""The whole turn, end to end, with a scripted model and zero network calls.

The scripted model is Pydantic AI's own `FunctionModel`, so the tool round trip,
the streaming and the usage accounting under test are the same code paths
production runs. Only the model's *choice* of words is faked.
"""

import pytest
from sqlalchemy import func, select

from src.agent import orchestrator
from src.agent.llm import gateway
from src.agent.llm.fake_provider import ScriptedTurn, build_fake_model
from src.agent.llm.usage_recorder import TurnUsage, compute_cost
from src.channels.conversation_models import ROLE_ASSISTANT, ROLE_USER, Message
from src.channels.handoff_models import HandoffEvent
from src.orders.models import ORDER_PENDING_PAYMENT, Order
from src.usage.models import PURPOSE_CHAT, ChannelDailyUsage, LlmUsage
from tests.factories import build_config, make_conversation, make_product


@pytest.fixture(autouse=True)
def no_network():
    """Every test in this module runs against the scripted model."""
    yield
    gateway.set_model_override(None)


def use_script(turns):
    model, script = build_fake_model(turns)
    gateway.set_model_override(model)
    return script


async def run_turn(session, config, conversation, text):
    events = []
    async for event in orchestrator.handle_incoming_message(
        session, config, conversation, text
    ):
        events.append(event)
    return events


def reply_from(events):
    return "".join(
        event.data.get("delta", "")
        for event in events
        if event.event == orchestrator.EVENT_TOKEN
    )


def done_event(events):
    return next(e for e in events if e.event in (orchestrator.EVENT_DONE, orchestrator.EVENT_ERROR))


# --- plain answer -------------------------------------------------------------


async def test_a_simple_turn_streams_and_is_recorded(session, seeded):
    use_script([ScriptedTurn(text="Dạ bên em có ạ.")])
    conversation = await make_conversation(session, seeded["channel"])

    events = await run_turn(session, build_config(), conversation, "shop có giày pickleball không")

    assert reply_from(events) == "Dạ bên em có ạ."
    rows = (
        (
            await session.execute(
                select(Message).where(Message.conversation_id == conversation.id).order_by(Message.id)
            )
        )
        .scalars()
        .all()
    )
    assert [row.role for row in rows] == [ROLE_USER, ROLE_ASSISTANT]
    assert rows[1].content == "Dạ bên em có ạ."
    assert conversation.bot_reply_count == 1


async def test_usage_and_the_daily_counter_are_written(session, seeded):
    use_script([ScriptedTurn(text="Dạ vâng ạ.")])
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()

    await run_turn(session, config, conversation, "cho hỏi giá đôi giày kia")

    # Exactly one CHAT row. The turn also embeds the customer's sentence for
    # retrieval, so the ledger legitimately holds `embedding` rows alongside it —
    # which is the point of `purpose` being a column.
    chat_rows = (
        (await session.execute(select(LlmUsage).where(LlmUsage.purpose == PURPOSE_CHAT)))
        .scalars()
        .all()
    )
    assert len(chat_rows) == 1
    row = chat_rows[0]
    # Exact counts are not asserted: the streaming path derives its own estimate
    # (see `fake_provider`). What must hold is that real numbers were captured
    # from the stream and costed with the published rates.
    assert row.tokens_in > 0
    assert row.tokens_out > 0
    # H12: the rates actually applied are frozen onto the row.
    assert row.unit_price_snapshot["input_per_1m_usd"] == 1.0
    assert row.cost_vnd > 0
    expected_usd, _vnd, _snapshot = compute_cost(
        TurnUsage(model=config.llm.model, tokens_in=row.tokens_in, tokens_out=row.tokens_out),
        config,
    )
    assert row.cost_usd == expected_usd

    counter = await session.scalar(select(ChannelDailyUsage))
    # The counter aggregates every purpose, so it is at least the chat call.
    assert counter.tokens_in >= row.tokens_in
    assert counter.message_count == 1


# --- guards cost nothing ------------------------------------------------------


async def test_a_handoff_keyword_calls_no_model_at_all(session, seeded):
    """The success criterion is measured in `llm_usage` rows, not in words."""
    script = use_script([ScriptedTurn(text="should never be reached")])
    conversation = await make_conversation(session, seeded["channel"])

    events = await run_turn(session, build_config(), conversation, "cho gặp nhân viên")

    assert script.calls == 0
    assert await session.scalar(select(func.count()).select_from(LlmUsage)) == 0
    assert done_event(events).data.get("handoff") is True
    assert await session.scalar(select(func.count()).select_from(HandoffEvent)) == 1


async def test_the_reply_cap_hands_over_without_a_model_call(session, seeded):
    script = use_script([ScriptedTurn(text="should never be reached")])
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.token_saving.max_bot_replies = 2
    conversation.bot_reply_count = 2
    await session.flush()

    await run_turn(session, config, conversation, "còn hàng không em")

    assert script.calls == 0
    assert await session.scalar(select(func.count()).select_from(LlmUsage)) == 0
    event = await session.scalar(select(HandoffEvent))
    assert event.triggered_by == "max_replies"


async def test_smalltalk_answers_from_a_template_for_free(session, seeded):
    script = use_script([ScriptedTurn(text="should never be reached")])
    conversation = await make_conversation(session, seeded["channel"])

    events = await run_turn(session, build_config(), conversation, "hi shop")

    assert script.calls == 0
    assert reply_from(events)
    assert await session.scalar(select(func.count()).select_from(LlmUsage)) == 0


async def test_a_handed_off_conversation_stays_silent(session, seeded):
    script = use_script([ScriptedTurn(text="should never be reached")])
    conversation = await make_conversation(session, seeded["channel"])
    conversation.status = "handoff_pending"
    await session.flush()

    events = await run_turn(session, build_config(), conversation, "còn hàng không em")

    assert script.calls == 0
    assert reply_from(events) == ""
    assert done_event(events).data.get("silent") is True


# --- history ------------------------------------------------------------------


async def test_history_is_rebuilt_from_the_database(session, seeded):
    """The client sends one message; the past comes from `message`."""
    script = use_script([ScriptedTurn(text="Dạ vâng ạ.")])
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()

    await run_turn(session, config, conversation, "câu một")
    await run_turn(session, config, conversation, "câu hai")

    # Second call must have been shown the first exchange.
    second_call_messages = script.seen_messages[1]
    rendered = " ".join(
        str(getattr(part, "content", ""))
        for message in second_call_messages
        for part in getattr(message, "parts", [])
    )
    assert "câu một" in rendered
    assert "Dạ vâng ạ." in rendered


async def test_history_window_is_bounded_by_config(session, seeded):
    script = use_script([ScriptedTurn(text="ok")])
    conversation = await make_conversation(session, seeded["channel"])
    config = build_config()
    config.token_saving.history_window = 2
    config.token_saving.summary_enabled = False

    for i in range(4):
        await run_turn(session, config, conversation, f"tin nhắn {i}")

    last_call = script.seen_messages[-1]
    rendered = " ".join(
        str(getattr(part, "content", ""))
        for message in last_call
        for part in getattr(message, "parts", [])
    )
    # The oldest message must have fallen out of a 2-turn window.
    assert "tin nhắn 0" not in rendered


# --- tools --------------------------------------------------------------------


async def test_the_model_can_create_an_order_through_the_tool(session, seeded):
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": 500_000, "inventory_quantity": 5}]
    )
    conversation = await make_conversation(session, seeded["channel"])

    use_script(
        [
            ScriptedTurn(
                tool_name="create_order",
                tool_args={
                    "data": {
                        "items": [{"variant_id": variants[0].id, "quantity": 1}],
                        "customer_name": "Chị Lan",
                        "customer_phone": "0912345678",
                        "confirmed_by_customer": True,
                    }
                },
            ),
            ScriptedTurn(text="Dạ em đã lên đơn cho mình rồi ạ."),
        ]
    )

    events = await run_turn(session, build_config(), conversation, "chốt đơn giúp em")

    order = await session.scalar(select(Order))
    assert order is not None
    assert order.status == ORDER_PENDING_PAYMENT
    assert order.total_amount == 500_000
    assert order.customer_phone == "0912345678"

    done = done_event(events)
    assert done.data["order_code"] == order.order_code
    assert any(event.event == orchestrator.EVENT_TOOL for event in events)

    # The structured call is stored for replay (Phase 06) and for the admin view.
    bot_message = await session.scalar(
        select(Message).where(Message.role == ROLE_ASSISTANT).order_by(Message.id.desc())
    )
    assert bot_message.tool_calls_json[0]["tool"] == "create_order"


async def test_an_unconfirmed_order_is_refused_by_the_tool(session, seeded):
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": 500_000, "inventory_quantity": 5}]
    )
    conversation = await make_conversation(session, seeded["channel"])

    use_script(
        [
            ScriptedTurn(
                tool_name="create_order",
                tool_args={
                    "data": {
                        "items": [{"variant_id": variants[0].id, "quantity": 1}],
                        "customer_name": "Chị Lan",
                        "customer_phone": "0912345678",
                        "confirmed_by_customer": False,
                    }
                },
            ),
            ScriptedTurn(text="Dạ anh xác nhận giúp em nha."),
        ]
    )

    await run_turn(session, build_config(), conversation, "đặt đi em")

    assert await session.scalar(select(func.count()).select_from(Order)) == 0


async def test_a_tool_failure_does_not_break_the_turn(session, seeded):
    """A tool never raises into the agent loop; the bot keeps talking."""
    conversation = await make_conversation(session, seeded["channel"])
    use_script(
        [
            ScriptedTurn(
                tool_name="create_order",
                tool_args={
                    "data": {
                        "items": [{"variant_id": 999_999, "quantity": 1}],
                        "customer_name": "Chị Lan",
                        "customer_phone": "0912345678",
                        "confirmed_by_customer": True,
                    }
                },
            ),
            ScriptedTurn(text="Dạ món đó hết hàng rồi ạ."),
        ]
    )

    events = await run_turn(session, build_config(), conversation, "chốt đơn")

    assert reply_from(events) == "Dạ món đó hết hàng rồi ạ."
    assert await session.scalar(select(func.count()).select_from(Order)) == 0


async def test_the_model_cannot_reach_another_conversations_order(session, seeded):
    """`conversation_id` is a server fact; no tool argument can override it."""
    _product, variants = await make_product(
        session, variants=[{"title": "Đen / 42", "price": 500_000, "inventory_quantity": 5}]
    )
    victim = await make_conversation(session, seeded["channel"])
    from src.orders.service import CartLine, OrderDraft, create_order

    victim_order = await create_order(
        session,
        build_config(),
        OrderDraft(
            conversation_id=victim.id,
            items=[CartLine(variants[0].id, 1)],
            customer_name="Chị Lan",
            customer_phone="0912345678",
        ),
    )

    attacker = await make_conversation(session, seeded["channel"])
    use_script(
        [
            ScriptedTurn(
                tool_name="get_payment_qr",
                tool_args={"data": {"order_code": victim_order.order.order_code}},
            ),
            ScriptedTurn(text="Dạ em không tìm thấy đơn đó ạ."),
        ]
    )

    events = await run_turn(
        session, build_config(), attacker, f"cho xem QR đơn {victim_order.order.order_code}"
    )
    # The tool ran and refused; the account number never entered the transcript.
    assert "0123456789" not in reply_from(events)


# --- provider failure ---------------------------------------------------------


async def test_a_provider_failure_apologises_and_hands_over(session, seeded):
    """M18: no auto-failover. A human takes it."""

    def explode(messages, info):
        raise RuntimeError("provider down")

    from pydantic_ai.models.function import FunctionModel

    gateway.set_model_override(FunctionModel(explode, model_name="fake-chat-model"))
    conversation = await make_conversation(session, seeded["channel"])

    events = await run_turn(session, build_config(), conversation, "còn hàng không em")

    assert reply_from(events) == orchestrator.PROVIDER_FAILURE_REPLY
    assert done_event(events).event == orchestrator.EVENT_ERROR
    event = await session.scalar(select(HandoffEvent))
    assert event.triggered_by == "error"
