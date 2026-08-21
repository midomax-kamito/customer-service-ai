"""Conversation list, transcript, rating and manual handoff.

The rating endpoint is the one Phase 06 depends on, so its rules get the most
attention: only an assistant message, only -1 or 1, and the score survives the
reviewer's account being deleted.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from src.auth.models import AppUser
from src.channels.conversation_models import (
    ROLE_ASSISTANT,
    ROLE_USER,
    STATUS_HANDOFF_PENDING,
    Message,
)
from src.channels.handoff_models import TRIGGER_MANUAL, HandoffEvent
from src.channels.models import CHANNEL_PREVIEW, Channel
from src.core.time_utils import utc_now
from tests.conftest import ADMIN_EMAIL, login
from tests.factories import make_conversation


async def add_turn(session, conversation, *, user_text="alo shop", bot_text="Dạ em nghe ạ."):
    """One user message and one bot reply, in that order."""
    rows = [
        Message(workspace_id=1, conversation_id=conversation.id, role=ROLE_USER, content=user_text),
        Message(
            workspace_id=1,
            conversation_id=conversation.id,
            role=ROLE_ASSISTANT,
            content=bot_text,
            model="fake-chat-model",
            tokens_in=120,
            tokens_out=18,
            latency_ms=900,
        ),
    ]
    session.add_all(rows)
    await session.flush()
    return rows


@pytest.fixture
async def conversation_with_turn(session, seeded):
    conversation = await make_conversation(session, seeded["channel"])
    conversation.customer_name = "Chị Hà"
    conversation.customer_phone = "0912345678"
    conversation.last_message_at = utc_now()
    user_message, bot_message = await add_turn(session, conversation)
    await session.commit()
    return conversation, user_message, bot_message


async def test_list_hides_sandbox_by_default(client, seeded, session):
    """A preview chat must not sit in the middle of the customer list (C2)."""
    real = await make_conversation(session, seeded["channel"])
    real.last_message_at = utc_now()

    preview_channel = Channel(workspace_id=1, type=CHANNEL_PREVIEW, name="Preview")
    session.add(preview_channel)
    await session.flush()
    await make_conversation(session, preview_channel, is_sandbox=True)
    await session.commit()

    await login(client)
    body = (await client.get("/api/admin/conversations")).json()
    assert body["total"] == 1
    assert body["items"][0]["id"] == str(real.id)

    # ...but findable on purpose, which is how a preview gets debugged.
    sandboxed = (await client.get("/api/admin/conversations?is_sandbox=true")).json()
    assert sandboxed["total"] == 1
    assert sandboxed["items"][0]["is_sandbox"] is True


async def test_list_reports_the_channel_name_and_turn_count(client, conversation_with_turn):
    await login(client)
    item = (await client.get("/api/admin/conversations")).json()["items"][0]
    assert item["channel_name"] == "Web widget"
    assert item["message_count"] == 2


async def test_search_matches_phone_and_name(client, conversation_with_turn):
    await login(client)
    assert (await client.get("/api/admin/conversations?q=0912345678")).json()["total"] == 1
    assert (await client.get("/api/admin/conversations?q=Hà")).json()["total"] == 1
    assert (await client.get("/api/admin/conversations?q=khong-co-ai")).json()["total"] == 0


async def test_filters_are_applied_in_sql(client, conversation_with_turn, session):
    conversation, _, _ = conversation_with_turn
    await login(client)

    assert (await client.get("/api/admin/conversations?channel_type=web")).json()["total"] == 1
    assert (
        await client.get("/api/admin/conversations?channel_type=messenger")
    ).json()["total"] == 0
    assert (await client.get("/api/admin/conversations?status=active")).json()["total"] == 1
    assert (await client.get("/api/admin/conversations?status=closed")).json()["total"] == 0
    assert conversation.id is not None


async def test_date_range_uses_local_days(client, conversation_with_turn):
    await login(client)
    today = utc_now().date().isoformat()
    tomorrow = (utc_now() + timedelta(days=1)).date().isoformat()

    assert (await client.get(f"/api/admin/conversations?from={today}")).json()["total"] == 1
    assert (await client.get(f"/api/admin/conversations?from={tomorrow}")).json()["total"] == 0


async def test_detail_returns_the_transcript_in_order(client, conversation_with_turn):
    conversation, _, _ = conversation_with_turn
    await login(client)

    body = (await client.get(f"/api/admin/conversations/{conversation.id}")).json()
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["tokens_in"] == 120
    assert body["message_count"] == 2


async def test_rating_a_bot_reply_records_who_and_when(client, conversation_with_turn, session):
    conversation, _, bot_message = conversation_with_turn
    await login(client)

    response = await client.post(
        f"/api/admin/conversations/{conversation.id}/messages/{bot_message.id}/rating",
        json={"rating": 1, "note": "Trả lời đúng giá"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["rating"] == 1

    await session.refresh(bot_message)
    admin = await session.scalar(select(AppUser).where(AppUser.email == ADMIN_EMAIL))
    assert bot_message.rating == 1
    assert bot_message.rating_note == "Trả lời đúng giá"
    assert bot_message.rated_by == admin.id
    assert bot_message.rated_at is not None


async def test_a_customer_message_cannot_be_rated(client, conversation_with_turn):
    """Phase 06 would have to filter these back out, so they are refused here."""
    conversation, user_message, _ = conversation_with_turn
    await login(client)

    response = await client.post(
        f"/api/admin/conversations/{conversation.id}/messages/{user_message.id}/rating",
        json={"rating": -1},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "rating_not_applicable"


async def test_zero_is_not_a_rating(client, conversation_with_turn):
    """`not rated` is NULL. A neutral score would be indistinguishable from it."""
    conversation, _, bot_message = conversation_with_turn
    await login(client)

    response = await client.post(
        f"/api/admin/conversations/{conversation.id}/messages/{bot_message.id}/rating",
        json={"rating": 0},
    )
    assert response.status_code == 422


async def test_rating_a_message_from_another_conversation_is_refused(
    client, conversation_with_turn, session, seeded
):
    """The id pair is checked, so a stray message id cannot be scored."""
    _, _, bot_message = conversation_with_turn
    other = await make_conversation(session, seeded["channel"])
    await session.commit()

    await login(client)
    response = await client.post(
        f"/api/admin/conversations/{other.id}/messages/{bot_message.id}/rating",
        json={"rating": 1},
    )
    assert response.status_code == 404


async def test_the_score_outlives_the_reviewer(client, conversation_with_turn, session):
    """`rated_by` is SET NULL: deleting a colleague must not erase their judgement."""
    conversation, _, bot_message = conversation_with_turn
    await login(client)
    await client.post(
        f"/api/admin/conversations/{conversation.id}/messages/{bot_message.id}/rating",
        json={"rating": -1, "note": "Bịa giá"},
    )

    admin = await session.scalar(select(AppUser).where(AppUser.email == ADMIN_EMAIL))
    await session.delete(admin)
    await session.commit()

    await session.refresh(bot_message)
    assert bot_message.rating == -1
    assert bot_message.rating_note == "Bịa giá"
    assert bot_message.rated_by is None


async def test_manual_handoff_goes_through_the_same_path_as_a_guard(
    client, conversation_with_turn, session
):
    conversation, _, _ = conversation_with_turn
    await login(client)

    response = await client.post(
        f"/api/admin/conversations/{conversation.id}/handoff",
        json={"reason": "Khách hỏi chuyện ngoài phạm vi"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == STATUS_HANDOFF_PENDING

    event = await session.scalar(
        select(HandoffEvent).where(HandoffEvent.conversation_id == conversation.id)
    )
    assert event is not None
    assert event.triggered_by == TRIGGER_MANUAL


async def test_conversations_require_authentication(client, seeded):
    assert (await client.get("/api/admin/conversations")).status_code == 401
