"""C2: a preview conversation must be quarantined the moment it is created.

The plan's rule is that this isolation lands in Phase 04 rather than in Phase 06,
so these assertions are the gate that stops it slipping.
"""

from sqlalchemy import select

from src.channels.conversation_models import Conversation
from src.channels.models import CHANNEL_PREVIEW, Channel
from tests.conftest import login
from tests.factories import make_conversation


async def test_a_preview_conversation_is_always_sandbox(client, seeded, session):
    await login(client)
    response = await client.post("/api/admin/preview/conversations")
    assert response.status_code == 201, response.text

    conversation = await session.scalar(
        select(Conversation).where(Conversation.id == response.json()["conversation_id"])
    )
    assert conversation.is_sandbox is True
    assert conversation.channel_type == CHANNEL_PREVIEW


async def test_the_preview_channel_is_created_once(client, seeded, session):
    await login(client)
    await client.post("/api/admin/preview/conversations")
    await client.post("/api/admin/preview/conversations")

    channels = (
        (await session.execute(select(Channel).where(Channel.type == CHANNEL_PREVIEW)))
        .scalars()
        .all()
    )
    assert len(channels) == 1


async def test_a_draft_version_can_be_pinned(client, seeded, session):
    """This is what makes the preview screen show the DRAFT's behaviour."""
    await login(client)
    version_id = seeded["version"].id

    response = await client.post(
        f"/api/admin/preview/conversations?config_version_id={version_id}"
    )
    assert response.json()["config_version_id"] == version_id


async def test_deleting_a_real_conversation_is_refused(client, seeded, session):
    """The cleanup endpoint must never become a way to erase customer history."""
    real = await make_conversation(session, seeded["channel"])
    await session.commit()

    await login(client)
    response = await client.delete(f"/api/admin/preview/conversations/{real.id}")
    assert response.status_code == 404

    still_there = await session.scalar(
        select(Conversation).where(Conversation.id == real.id)
    )
    assert still_there is not None


async def test_deleting_a_preview_conversation_works(client, seeded, session):
    await login(client)
    created = await client.post("/api/admin/preview/conversations")
    conversation_id = created.json()["conversation_id"]

    assert (
        await client.delete(f"/api/admin/preview/conversations/{conversation_id}")
    ).status_code == 204
    assert (
        await session.scalar(select(Conversation).where(Conversation.id == conversation_id))
    ) is None


async def test_preview_requires_authentication(client, seeded):
    assert (await client.post("/api/admin/preview/conversations")).status_code == 401


async def test_retention_comes_from_config(client, seeded):
    await login(client)
    body = (await client.get("/api/admin/preview/retention")).json()
    assert body["preview_retention_days"] >= 1
