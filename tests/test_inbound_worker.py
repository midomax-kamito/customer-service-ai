"""The worker that answers a channel message, and the sweep that rescues it.

Two properties under test, both of them "the customer still gets an answer":

* the worker turns a stored message into a delivered reply, and every way that
  can fail escalates to a human instead of dying quietly;
* if the worker never ran at all, `retry_unanswered` finds the message and
  queues it again — which is what makes an at-most-once queue survivable.
"""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import respx
from sqlalchemy import func, select, update

from src.agent.llm import gateway
from src.agent.llm.fake_provider import ScriptedTurn, build_fake_model
from src.app.settings import get_settings
from src.channels.conversation_models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    STATUS_HANDOFF_HUMAN,
    STATUS_HANDOFF_PENDING,
    Conversation,
    InboundEvent,
    Message,
)
from src.channels.models import CHANNEL_MESSENGER, Channel
from src.core.crypto import encrypt
from src.core.time_utils import utc_now
from src.worker.tasks.process_inbound_message import process_inbound_message
from src.worker.tasks.retry_unanswered import retry_unanswered
from tests.factories import make_conversation

PAGE_ID = "111222333"
PSID = "444555666"
GRAPH = "https://graph.facebook.com/v25.0"


BOT_REPLY = "Dạ size 42 bên em còn ạ."


@pytest.fixture(autouse=True)
def scripted_model():
    """No network, and — more importantly — no accidental pass.

    Without this the real Google client is used, the call 404s, and the
    orchestrator's provider-failure path returns an apology that looks enough
    like a reply to make a naive assertion green. Every test here must exercise
    the SUCCESS path unless it says otherwise.
    """
    model, script = build_fake_model([ScriptedTurn(text=BOT_REPLY)])
    gateway.set_model_override(model)
    yield script
    gateway.set_model_override(None)


@pytest.fixture(autouse=True)
def no_telegram():
    """Notifications are covered in `test_handoff_flow`; keep them out of here."""
    settings = get_settings()
    previous = settings.telegram_bot_token
    settings.telegram_bot_token = ""
    yield
    settings.telegram_bot_token = previous


@pytest.fixture
async def messenger(session, seeded):
    blob, version = encrypt("EAAG-page-token")
    channel = Channel(
        workspace_id=1,
        type=CHANNEL_MESSENGER,
        name="Shop Page",
        external_id=PAGE_ID,
        credentials_encrypted=blob,
        key_version=version,
    )
    session.add(channel)
    await session.flush()

    conversation = await make_conversation(session, channel)
    conversation.external_thread_id = PSID
    conversation.last_customer_message_at = utc_now()
    message = Message(
        workspace_id=1,
        conversation_id=conversation.id,
        role=ROLE_USER,
        content="Giày size 42 còn không shop?",
        external_message_id="m_abc",
    )
    session.add(message)
    await session.commit()
    return {"channel": channel, "conversation": conversation, "message": message}


def _send_ok():
    return respx.post(f"{GRAPH}/{PAGE_ID}/messages").mock(
        return_value=httpx.Response(200, json={"message_id": "m_out"})
    )


# -- the happy path ---------------------------------------------------------


@respx.mock
async def test_the_reply_is_generated_once_and_delivered(
    session, messenger, fake_published_config
):
    await fake_published_config()
    send = _send_ok()

    result = await process_inbound_message(
        str(messenger["conversation"].id), messenger["message"].id
    )

    assert result["sent"] is True
    assert send.called
    # The customer's turn was written by the webhook; the worker must not write
    # it a second time or the model sees the question twice.
    assert (
        await session.scalar(
            select(func.count()).select_from(Message).where(Message.role == ROLE_USER)
        )
        == 1
    )
    reply = await session.scalar(
        select(Message).where(Message.role == ROLE_ASSISTANT).order_by(Message.id.desc())
    )
    assert reply.content == BOT_REPLY
    assert reply.external_message_id == "m_out"


@respx.mock
async def test_a_sticker_gets_a_template_and_never_calls_the_model(
    session, messenger, fake_published_config
):
    config = await fake_published_config()
    send = _send_ok()

    with patch("src.agent.orchestrator.handle_incoming_message") as model:
        result = await process_inbound_message(
            str(messenger["conversation"].id), messenger["message"].id, True
        )

    assert result["template"] is True
    model.assert_not_called()
    reply = await session.scalar(
        select(Message).where(Message.role == ROLE_ASSISTANT).order_by(Message.id.desc())
    )
    expected = config.payload["channels"].get("unsupported_message_reply")
    assert reply.content == (expected or reply.content)
    assert send.called


# -- failures escalate ------------------------------------------------------


@respx.mock
async def test_sending_outside_the_window_hands_the_conversation_to_a_human(
    session, messenger, fake_published_config
):
    """No tag is permitted by default, so there is nothing to retry — the fix is
    a person, and the customer must not be left silent."""
    await fake_published_config()
    conversation = messenger["conversation"]
    await session.execute(
        update(Conversation)
        .where(Conversation.id == conversation.id)
        .values(last_customer_message_at=utc_now() - timedelta(hours=48))
    )
    await session.commit()
    send = respx.post(f"{GRAPH}/{PAGE_ID}/messages")

    result = await process_inbound_message(str(conversation.id), messenger["message"].id)

    assert result["sent"] is False
    # Never even attempted: the guard is ours, not Meta's.
    assert not send.called
    await session.refresh(conversation)
    assert conversation.status == STATUS_HANDOFF_PENDING


@respx.mock
async def test_an_expired_token_disables_the_channel_and_escalates(
    session, messenger, fake_published_config
):
    """Every later send would fail identically. Switching the channel off stops
    the bot burning its retry budget on a credential nobody has replaced."""
    await fake_published_config()
    respx.post(f"{GRAPH}/{PAGE_ID}/messages").mock(
        return_value=httpx.Response(
            400, json={"error": {"code": 190, "message": "token expired"}}
        )
    )

    result = await process_inbound_message(
        str(messenger["conversation"].id), messenger["message"].id
    )

    assert result["sent"] is False
    channel = await session.get(Channel, messenger["channel"].id)
    await session.refresh(channel)
    assert channel.is_enabled is False
    assert "190" in (channel.last_error or "") or "token" in (channel.last_error or "").lower()


async def test_a_disabled_channel_is_skipped(session, messenger, fake_published_config):
    await fake_published_config()
    messenger["channel"].is_enabled = False
    await session.commit()

    result = await process_inbound_message(
        str(messenger["conversation"].id), messenger["message"].id
    )

    assert result == {"skipped": "channel_unavailable"}


async def test_a_missing_conversation_is_skipped_rather_than_crashing(
    session, messenger, fake_published_config
):
    import uuid

    await fake_published_config()
    result = await process_inbound_message(str(uuid.uuid4()), messenger["message"].id)
    assert result == {"skipped": "conversation_missing"}


# -- the recovery sweep -----------------------------------------------------


async def test_a_message_nobody_answered_is_requeued(
    session, messenger, fake_published_config
):
    """Worker died between BRPOP and commit. Without this sweep the customer
    never hears back and nothing in the system knows."""
    await fake_published_config()
    await session.execute(
        update(Message)
        .where(Message.id == messenger["message"].id)
        .values(created_at=utc_now() - timedelta(minutes=30))
    )
    await session.commit()

    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as kiq:
        result = await retry_unanswered()

    assert result["requeued"] == 1
    kiq.assert_awaited_once()


async def test_a_message_that_was_answered_is_left_alone(
    session, messenger, fake_published_config
):
    await fake_published_config()
    session.add(
        Message(
            workspace_id=1,
            conversation_id=messenger["conversation"].id,
            role=ROLE_ASSISTANT,
            content="Dạ còn size 42 ạ",
        )
    )
    await session.execute(
        update(Message)
        .where(Message.id == messenger["message"].id)
        .values(created_at=utc_now() - timedelta(minutes=30))
    )
    await session.commit()

    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as kiq:
        result = await retry_unanswered()

    assert result["requeued"] == 0
    kiq.assert_not_awaited()


async def test_a_recent_message_is_not_requeued_out_from_under_the_worker(
    session, messenger, fake_published_config
):
    """A turn in flight is normal. Requeueing it would double the model spend."""
    await fake_published_config()

    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as kiq:
        result = await retry_unanswered()

    assert result["requeued"] == 0
    kiq.assert_not_awaited()


async def test_a_conversation_a_human_owns_is_never_requeued(
    session, messenger, fake_published_config
):
    """The bot waking up to talk over a staff member is worse than a slow reply."""
    await fake_published_config()
    messenger["conversation"].status = STATUS_HANDOFF_PENDING
    await session.execute(
        update(Message)
        .where(Message.id == messenger["message"].id)
        .values(created_at=utc_now() - timedelta(minutes=30))
    )
    await session.commit()

    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as kiq:
        result = await retry_unanswered()

    assert result["requeued"] == 0
    kiq.assert_not_awaited()


async def test_a_dedup_row_with_no_message_is_reported(
    session, messenger, fake_published_config
):
    """H10's nastier half: the event is marked seen, so Meta's retry of the same
    `mid` is swallowed. Nothing can be requeued — it has to reach a human."""
    await fake_published_config()
    session.add(
        InboundEvent(
            channel_id=messenger["channel"].id,
            external_event_id="m_orphan",
            received_at=utc_now() - timedelta(minutes=30),
            message_id=None,
        )
    )
    await session.commit()

    result = await retry_unanswered()

    assert result["orphaned_events"] == 1


# -- guards repeated outside the orchestrator -------------------------------


@respx.mock
async def test_a_sticker_never_gets_a_reply_on_a_handed_off_conversation(
    session, messenger, fake_published_config
):
    """The template path skips the orchestrator, so guard 1 is repeated in the
    worker. Without it the bot answers on top of the staff member who is already
    typing in Business Suite."""
    await fake_published_config()
    messenger["conversation"].status = STATUS_HANDOFF_HUMAN
    await session.commit()
    send = _send_ok()

    result = await process_inbound_message(
        str(messenger["conversation"].id), messenger["message"].id, True
    )

    assert result == {"skipped": "conversation_not_active"}
    assert not send.called
    await session.refresh(messenger["conversation"])
    assert messenger["conversation"].bot_reply_count == 0


@respx.mock
async def test_an_over_long_message_gets_a_template_not_a_model_call(
    session, messenger, fake_published_config, scripted_model
):
    """Plan step 15. A wall of text would spend the whole prompt budget on one
    turn to answer a question the customer had not finished asking."""
    config = await fake_published_config(**{"limits.max_message_chars": 50})
    messenger["message"].content = "dài" * 200
    await session.commit()
    send = _send_ok()

    result = await process_inbound_message(
        str(messenger["conversation"].id), messenger["message"].id
    )

    assert result["template"] is True
    assert scripted_model.calls == 0
    reply = await session.scalar(
        select(Message).where(Message.role == ROLE_ASSISTANT).order_by(Message.id.desc())
    )
    assert reply.content == config.payload["channels"]["too_long_message_reply"]
    assert send.called


async def test_the_sweep_ignores_channels_it_cannot_reply_on(
    session, seeded, fake_published_config
):
    """A web-widget message has no adapter, so requeueing it is pointless — and
    because the sweep is `ORDER BY id LIMIT n`, those unfixable rows would sit at
    the head of every run and starve the ones that can actually be saved."""
    await fake_published_config()
    from tests.factories import make_conversation

    web = await session.get(Channel, seeded["channel"].id)
    conversation = await make_conversation(session, web)
    session.add(
        Message(
            workspace_id=1,
            conversation_id=conversation.id,
            role=ROLE_USER,
            content="alo shop",
            created_at=utc_now() - timedelta(minutes=30),
        )
    )
    await session.commit()

    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as kiq:
        result = await retry_unanswered()

    assert result["requeued"] == 0
    kiq.assert_not_awaited()


async def test_a_stranded_sticker_is_requeued_as_unsupported(
    session, messenger, fake_published_config
):
    """Recovery must not turn a sticker into a model call."""
    await fake_published_config()
    await session.execute(
        update(Message)
        .where(Message.id == messenger["message"].id)
        .values(content="[sticker]", created_at=utc_now() - timedelta(minutes=30))
    )
    await session.commit()

    with patch(
        "src.worker.tasks.process_inbound_message.process_inbound_message.kiq",
        new_callable=AsyncMock,
    ) as kiq:
        await retry_unanswered()

    assert kiq.await_args.args[2] is True
