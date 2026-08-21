"""Meta webhook payload -> `NormalizedMessage`.

Messenger and Instagram share one app, one endpoint and one payload shape; the
only difference is the top-level `object` (`page` vs `instagram`). Every dialect
difference between the two is confined to this module, which is what lets the
adapters below it stay nearly identical.

The three filters that matter, and why:

* **echo** — a message the Page itself sent comes back through the webhook. Reply
  to it and the bot answers itself, forever, spending real tokens on both sides.
* **delivery / read** — receipts, not conversation. Treating them as turns would
  double every reply.
* **attachments** — a sticker or voice note has no text to reason about. It gets
  a template line from config; sending it to the model costs money to be told
  nothing.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from src.channels.base_adapter import (
    KIND_DELIVERY,
    KIND_ECHO,
    KIND_MESSAGE,
    KIND_POSTBACK,
    KIND_READ,
    KIND_UNSUPPORTED,
    NormalizedMessage,
)
from src.channels.models import CHANNEL_INSTAGRAM, CHANNEL_MESSENGER

logger = logging.getLogger(__name__)

# Top-level `object` -> our channel type.
OBJECT_TO_CHANNEL = {"page": CHANNEL_MESSENGER, "instagram": CHANNEL_INSTAGRAM}

STICKER_TYPE = "sticker"


def channel_type_for(payload: dict[str, Any]) -> str | None:
    return OBJECT_TO_CHANNEL.get(str(payload.get("object", "")))


def parse_payload(payload: dict[str, Any]) -> list[NormalizedMessage]:
    """Flatten `entry[].messaging[]` into normalized events.

    Returns EVERY event, including the ones that will be ignored: the caller
    needs to see an echo to log that it dropped one, and a webhook that silently
    returns an empty list is indistinguishable from a parser bug.
    """
    channel_type = channel_type_for(payload)
    if channel_type is None:
        logger.warning("meta_payload_unknown_object", extra={"object": payload.get("object")})
        return []

    events: list[NormalizedMessage] = []
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        # Instagram sometimes labels the list `standby` when another app owns
        # the thread. Those are informational; we parse them so the caller can
        # count them, and `KIND_*` keeps them out of the agent.
        for item in (entry.get("messaging") or entry.get("standby") or []):
            if isinstance(item, dict):
                events.append(_parse_item(item, channel_type))
    return events


def _parse_item(item: dict[str, Any], channel_type: str) -> NormalizedMessage:
    sender = str((item.get("sender") or {}).get("id") or "")
    recipient = str((item.get("recipient") or {}).get("id") or "")
    stamp = _to_datetime(item.get("timestamp"))

    base = {
        "channel_type": channel_type,
        "recipient_id": recipient,
        "sender_id": sender,
        "timestamp": stamp,
    }

    if "delivery" in item:
        return NormalizedMessage(kind=KIND_DELIVERY, **base)
    if "read" in item:
        return NormalizedMessage(kind=KIND_READ, **base)
    if "postback" in item:
        postback = item["postback"] or {}
        return NormalizedMessage(
            kind=KIND_POSTBACK,
            external_message_id=str(postback.get("mid") or ""),
            # The payload is what the button MEANS; the title is what it said.
            text=str(postback.get("payload") or postback.get("title") or ""),
            **base,
        )

    message = item.get("message")
    if not isinstance(message, dict):
        return NormalizedMessage(kind=KIND_UNSUPPORTED, unsupported_type="unknown", **base)

    mid = str(message.get("mid") or "")
    if message.get("is_echo"):
        return NormalizedMessage(kind=KIND_ECHO, external_message_id=mid, **base)

    text = str(message.get("text") or "").strip()
    attachments = [a for a in (message.get("attachments") or []) if isinstance(a, dict)]

    if text:
        # Text wins even when an attachment rode along: the customer said
        # something, and that is what we can actually answer.
        return NormalizedMessage(
            kind=KIND_MESSAGE,
            external_message_id=mid,
            text=text,
            attachments=attachments,
            **base,
        )

    if attachments or message.get("sticker_id"):
        return NormalizedMessage(
            kind=KIND_UNSUPPORTED,
            external_message_id=mid,
            attachments=attachments,
            unsupported_type=_attachment_type(message, attachments),
            **base,
        )

    # An empty message body — a reaction, an unsend, something new Meta shipped.
    return NormalizedMessage(
        kind=KIND_UNSUPPORTED, external_message_id=mid, unsupported_type="unknown", **base
    )


def _attachment_type(message: dict[str, Any], attachments: list[dict[str, Any]]) -> str:
    """Name what arrived, for the log line and the template reply."""
    if message.get("sticker_id"):
        return STICKER_TYPE
    if attachments:
        return str(attachments[0].get("type") or "unknown")
    return "unknown"


def _to_datetime(value: object) -> datetime | None:
    """Meta timestamps are epoch MILLISECONDS, not seconds.

    Reading them as seconds puts every conversation in 1970, which then makes the
    24h window check pass for messages that are actually years stale.
    """
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=UTC)  # type: ignore[arg-type]
    except (TypeError, ValueError, OSError, OverflowError):
        return None
