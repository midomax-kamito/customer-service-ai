"""Request/response bodies for the public widget.

Every string here has a `max_length`. This is the one surface an anonymous
stranger can POST to, so bounding the body is not tidiness — it is the cheapest
denial-of-service control there is, applied before any handler runs.

The message length is bounded TWICE: a hard ceiling here (a schema needs a
literal) and the operator's `limits.max_message_chars` inside the handler. The
config value is the business rule; this one only stops a 5 MB body from being
parsed at all.
"""

import uuid

from pydantic import BaseModel, ConfigDict, Field

# Absolute ceiling, deliberately far above any sane `limits.max_message_chars`.
# Not a business value: the operator's limit is what actually truncates.
ABSOLUTE_MESSAGE_CEILING = 20_000


class WidgetModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionRequest(WidgetModel):
    # Whatever the browser kept from last time. Unverifiable input by nature, so
    # a bad value starts a new chat rather than failing.
    session_token: str | None = Field(default=None, max_length=2000)


class HistoryTurn(WidgetModel):
    role: str
    content: str
    created_at: str


class SessionResponse(WidgetModel):
    session_token: str
    conversation_id: uuid.UUID
    status: str
    handoff: bool
    # Whether to show the call-back form once handed over (`handoff.web_widget_ask_phone`).
    ask_phone: bool
    # Sent so the widget can stop a customer mid-typing instead of letting the
    # server truncate silently. The frontend holds no business value of its own.
    max_message_chars: int
    # Hosts the widget will render a QR image from. Sent by the server rather
    # than compiled into the bundle so switching payment provider is a backend
    # change, not a redeploy of a script that lives on shop pages.
    qr_image_hosts: list[str]
    history: list[HistoryTurn]


class WidgetChatRequest(WidgetModel):
    text: str = Field(min_length=1, max_length=ABSOLUTE_MESSAGE_CEILING)


class ContactRequest(WidgetModel):
    phone: str = Field(min_length=6, max_length=32)
    name: str | None = Field(default=None, max_length=200)


class ContactResponse(WidgetModel):
    ok: bool
    message: str
