"""The public widget API. Three endpoints, no cookies, no admin auth.

    POST /api/widget/session   mint or resume a signed session, return history
    POST /api/widget/chat      one message in, SSE tokens out (C3: in-request)
    POST /api/widget/contact   capture a phone number after a handoff

C3: there is deliberately no `messages` + `stream?message_id=` pair. Handing a
turn to a worker and then streaming its tokens back out of another process needs
a token transport nobody designed; the widget runs the orchestrator inside the
request, exactly like the admin preview.

Everything a customer can influence is bounded here: body length, message
length, requests per minute per IP and per conversation, and which conversation
the token names.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Header, Request
from sse_starlette.sse import EventSourceResponse

from src.agent import orchestrator
from src.agent.chat_stream import NOT_FOUND, single_error, stream_turn
from src.auth.dependencies import SessionDep
from src.channels.web import session_token, widget_service
from src.channels.web.schemas import (
    ContactRequest,
    ContactResponse,
    SessionRequest,
    SessionResponse,
    WidgetChatRequest,
)
from src.config.resolver import get_config_or_default
from src.core.errors import UnauthorizedError
from src.core.rate_limit import client_ip, enforce
from src.orders.phone import InvalidPhoneError, normalise_vn_phone
from src.payments.vietqr import qr_image_hosts

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/widget", tags=["widget"])

SessionHeader = Annotated[str | None, Header(alias="X-Widget-Session")]

# Fields of the `done` event a customer may see. Token counts and cost are the
# shop's numbers; `order_code` and `payment_qr` are how the widget renders the
# checkout, so they stay.
PUBLIC_DONE_FIELDS = frozenset({"message_id", "order_code", "payment_qr", "handoff"})

PHONE_REJECTED = "Số điện thoại chưa đúng, mình nhập lại giúp em nha"
CONTACT_ACCEPTED = "Dạ em ghi nhận rồi, bạn nhân viên sẽ liên hệ mình sớm nha"


def _public_only(event: str, data: dict) -> dict:
    """Redaction applied to every widget stream (see `chat_stream.stream_turn`)."""
    if event != orchestrator.EVENT_DONE:
        return data
    return {key: value for key, value in data.items() if key in PUBLIC_DONE_FIELDS}


def _require_session(token: str | None) -> session_token.WidgetSession:
    try:
        return session_token.verify(token or "")
    except session_token.InvalidSessionToken as exc:
        # 401 for every failure mode — forged, malformed and expired look
        # identical from outside, and the widget's response to all three is the
        # same: ask for a new session.
        raise UnauthorizedError(str(exc)) from exc


@router.post("/session", response_model=SessionResponse)
async def open_session(
    body: SessionRequest, request: Request, session: SessionDep
) -> SessionResponse:
    """Start a chat, or resume the one this browser already had."""
    config = await get_config_or_default(session)
    await enforce("widget_session", client_ip(request), config.limits.widget_session_per_minute)

    channel = await widget_service.get_web_channel(session)

    # A token that fails verification is not an error here: the customer just
    # gets a fresh conversation, which is what "my chat expired" should feel like.
    previous = None
    if body.session_token:
        try:
            previous = session_token.verify(body.session_token).conversation_id
        except session_token.InvalidSessionToken:
            logger.info("widget_session_token_rejected")

    conversation, resumed = await widget_service.resume_or_create(session, channel, previous)
    history = (
        await widget_service.load_history(
            session, conversation, config.limits.widget_history_turns
        )
        if resumed
        else []
    )
    await session.commit()

    return SessionResponse(
        session_token=session_token.issue(
            conversation.id, channel.id, config.limits.widget_session_ttl_minutes
        ),
        conversation_id=conversation.id,
        status=conversation.status,
        handoff=widget_service.is_handed_off(conversation),
        ask_phone=config.handoff.web_widget_ask_phone,
        max_message_chars=config.limits.max_message_chars,
        qr_image_hosts=qr_image_hosts(config),
        history=history,
    )


@router.post("/chat")
async def chat(
    body: WidgetChatRequest,
    request: Request,
    session: SessionDep,
    x_widget_session: SessionHeader = None,
):
    """One turn, streamed. The conversation comes from the token, never the body."""
    widget_session = _require_session(x_widget_session)
    config = await get_config_or_default(session)

    # Two throttles on purpose: per IP stops a script, per conversation stops one
    # stolen token from being the expensive one.
    await enforce("widget_chat_ip", client_ip(request), config.limits.widget_chat_per_minute)
    await enforce(
        "widget_chat_conv",
        str(widget_session.conversation_id),
        config.limits.widget_chat_per_minute,
    )

    # The channel can be switched off mid-incident without a deploy.
    await widget_service.get_web_channel(session)

    conversation = await orchestrator.load_conversation(session, widget_session.conversation_id)
    if conversation is None or conversation.channel_id != widget_session.channel_id:
        return EventSourceResponse(single_error(NOT_FOUND), media_type="text/event-stream")

    text = body.text.strip()[: config.limits.max_message_chars]
    return EventSourceResponse(
        stream_turn(widget_session.conversation_id, text, redact=_public_only),
        media_type="text/event-stream",
    )


@router.post("/contact", response_model=ContactResponse)
async def submit_contact(
    body: ContactRequest,
    request: Request,
    session: SessionDep,
    x_widget_session: SessionHeader = None,
) -> ContactResponse:
    """Phone number for a call-back, asked for once a chat is handed to a human."""
    widget_session = _require_session(x_widget_session)
    config = await get_config_or_default(session)
    await enforce("widget_contact", client_ip(request), config.limits.widget_session_per_minute)

    conversation = await orchestrator.load_conversation(session, widget_session.conversation_id)
    if conversation is None or conversation.channel_id != widget_session.channel_id:
        raise UnauthorizedError("Phiên không hợp lệ")

    try:
        phone = normalise_vn_phone(body.phone)
    except InvalidPhoneError:
        # The validator's own message names the offending input; echoing it back
        # to a public surface is a small reflection hole for no benefit.
        return ContactResponse(ok=False, message=PHONE_REJECTED)

    conversation.customer_phone = phone
    if body.name:
        conversation.customer_name = body.name.strip()[:200]
    await session.commit()

    logger.info("widget_contact_captured", extra={"conversation_id": str(conversation.id)})
    return ContactResponse(ok=True, message=CONTACT_ACCEPTED)
