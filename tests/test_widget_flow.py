"""End to end through the public widget: session -> chat -> SSE -> order -> QR.

Runs over HTTP against the real app with a scripted model, so what is under test
is the actual route, the actual rate limiting and the actual event contract —
not a service call dressed up as a request.
"""

import json

import pytest
from sqlalchemy import select

from src.agent.llm import gateway
from src.agent.llm.fake_provider import ScriptedTurn, build_fake_model
from src.channels.conversation_models import Conversation


@pytest.fixture(autouse=True)
def no_network():
    yield
    gateway.set_model_override(None)


def use_script(turns):
    model, script = build_fake_model(turns)
    gateway.set_model_override(model)
    return script


def parse_sse(text: str) -> list[tuple[str, dict]]:
    """Minimal SSE reader: (event, data) pairs, in order."""
    events = []
    event_name = None
    for line in text.splitlines():
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and event_name:
            events.append((event_name, json.loads(line.split(":", 1)[1].strip())))
    return events


async def open_session(client) -> dict:
    response = await client.post("/api/widget/session", json={})
    assert response.status_code == 200, response.text
    return response.json()


async def test_a_customer_gets_streamed_tokens(client, fake_published_config):
    await fake_published_config()
    use_script([ScriptedTurn(text="Dạ bên em còn size 42 nha.")])
    opened = await open_session(client)

    response = await client.post(
        "/api/widget/chat",
        json={"text": "shop còn giày size 42 hông"},
        headers={"X-Widget-Session": opened["session_token"]},
    )
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    # SSE must never be compressed: a buffered stream is not a stream.
    assert "content-encoding" not in response.headers

    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert "token" in names and names[-1] == "done"
    assert "".join(data.get("delta", "") for name, data in events if name == "token")


async def test_done_event_hides_cost_from_customers(client, fake_published_config):
    """The admin preview sees tokens and VND; a buyer must not."""
    await fake_published_config()
    use_script([ScriptedTurn(text="Dạ vâng ạ.")])
    opened = await open_session(client)

    response = await client.post(
        "/api/widget/chat",
        json={"text": "chào shop"},
        headers={"X-Widget-Session": opened["session_token"]},
    )
    done = [data for name, data in parse_sse(response.text) if name == "done"][0]

    assert "cost_vnd" not in done
    assert "tokens_in" not in done and "tokens_out" not in done
    # What the widget legitimately needs to render stays.
    assert set(done) <= {"message_id", "order_code", "payment_qr", "handoff"}


async def test_history_comes_back_from_the_server(client, fake_published_config):
    await fake_published_config()
    use_script([ScriptedTurn(text="Dạ em nghe ạ.")])
    opened = await open_session(client)

    await client.post(
        "/api/widget/chat",
        json={"text": "alo shop ơi"},
        headers={"X-Widget-Session": opened["session_token"]},
    )

    resumed = await client.post(
        "/api/widget/session", json={"session_token": opened["session_token"]}
    )
    history = resumed.json()["history"]
    assert [turn["role"] for turn in history] == ["user", "assistant"]
    assert history[0]["content"] == "alo shop ơi"


async def test_rate_limit_returns_429(client, fake_published_config):
    """Over the per-minute ceiling the customer gets a 429, not a bill."""
    await fake_published_config(**{"limits.widget_chat_per_minute": 2})
    use_script([ScriptedTurn(text="Dạ.")])
    opened = await open_session(client)
    headers = {"X-Widget-Session": opened["session_token"]}

    statuses = [
        (await client.post("/api/widget/chat", json={"text": "hỏi"}, headers=headers)).status_code
        for _ in range(4)
    ]
    assert 429 in statuses


async def test_a_widget_conversation_is_never_sandbox(client, fake_published_config, session):
    """Real customers must count towards the dashboard (the mirror of C2)."""
    await fake_published_config()
    opened = await open_session(client)

    conversation = await session.scalar(
        select(Conversation).where(Conversation.id == opened["conversation_id"])
    )
    assert conversation.is_sandbox is False
    assert conversation.channel_type == "web"


async def test_message_is_truncated_to_the_configured_limit(client, fake_published_config):
    """`limits.max_message_chars` is enforced server-side, not by the browser."""
    await fake_published_config(**{"limits.max_message_chars": 50})
    script = use_script([ScriptedTurn(text="Dạ.")])
    opened = await open_session(client)

    await client.post(
        "/api/widget/chat",
        json={"text": "a" * 500},
        headers={"X-Widget-Session": opened["session_token"]},
    )
    # Whatever reached the model, it was not 500 characters of it.
    sent = str(script.seen_messages)
    assert "a" * 500 not in sent
