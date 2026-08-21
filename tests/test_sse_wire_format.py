"""Pin the SSE wire format, because the browser clients parse it by hand.

Why this file exists: the widget and the admin preview both frame the stream
themselves (`EventSource` cannot POST). Both originally split frames on `"\\n\\n"`
and rendered nothing at all, because `sse-starlette` writes **CRLF** — the
separator is `\\r\\n\\r\\n`. Every backend test passed throughout, because they
parsed the response with `splitlines()`, which is CRLF-aware and therefore
exercised a parser the product does not have.

So these assertions are deliberately about BYTES, not about parsed events. If a
dependency upgrade changes the line endings, the frontends need changing too,
and this is the test that says so.

Found by opening `widget/public/demo.html` in a real browser, 2026-08-21.
"""

import pytest
from pydantic_ai.models.function import FunctionModel

from src.agent.llm import gateway
from src.agent.llm.fake_provider import ScriptedTurn, build_fake_model

CRLF = b"\r\n"
FRAME_SEPARATOR = b"\r\n\r\n"


@pytest.fixture(autouse=True)
def no_network():
    yield
    gateway.set_model_override(None)


# Deliberately not a greeting: the smalltalk guard answers those from a template
# without ever calling the model, which would make the provider-failure test
# assert against a path the provider never reached.
PRODUCT_QUESTION = "cho em hỏi giày pickleball size 42 còn hàng không"


async def widget_stream(client, text: str = PRODUCT_QUESTION) -> bytes:
    opened = await client.post("/api/widget/session", json={})
    response = await client.post(
        "/api/widget/chat",
        json={"text": text},
        headers={"X-Widget-Session": opened.json()["session_token"]},
    )
    return response.content


async def test_frames_are_separated_by_a_crlf_pair(client, fake_published_config):
    await fake_published_config()
    model, _ = build_fake_model([ScriptedTurn(text="Dạ em nghe ạ.")])
    gateway.set_model_override(model)

    raw = await widget_stream(client)

    assert CRLF in raw, "sse-starlette đổi sang LF — parser ở widget/admin phải sửa theo"
    assert FRAME_SEPARATOR in raw
    # The bug in one line: this is what the clients used to split on.
    assert b"\n\n" not in raw.replace(FRAME_SEPARATOR, b"")


async def test_every_frame_carries_an_event_and_a_data_line(client, fake_published_config):
    await fake_published_config()
    model, _ = build_fake_model([ScriptedTurn(text="Dạ em nghe ạ.")])
    gateway.set_model_override(model)

    raw = await widget_stream(client)
    frames = [f for f in raw.split(FRAME_SEPARATOR) if f.strip()]

    assert frames, "stream rỗng"
    for frame in frames:
        lines = frame.split(CRLF)
        assert any(line.startswith(b"event:") for line in lines), frame
        assert any(line.startswith(b"data:") for line in lines), frame


async def test_the_provider_failure_path_signals_handoff_on_the_error_event(
    client, fake_published_config
):
    """The widget shows its call-back form off THIS field, not off `done`.

    A failing provider never reaches `done`, so a client that only reads handoff
    from `done` silently drops it — which is what happened in the browser.
    """
    await fake_published_config()

    def explode(messages, info):
        raise RuntimeError("provider down")

    # A real `FunctionModel` whose function raises: the failure happens inside
    # the agent run, exactly where a 503 from Google surfaces.
    gateway.set_model_override(FunctionModel(explode))

    raw = await widget_stream(client)

    assert b"event: error" in raw
    assert b'"handoff": true' in raw
    # The apology reaches the customer as a normal token, before the error frame.
    assert b"event: token" in raw
    assert raw.index(b"event: token") < raw.index(b"event: error")
