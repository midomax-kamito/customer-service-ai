"""Parsing Meta webhook payloads.

The cases here are not hypothetical. Every one of them is a way the bot breaks in
production if the parser is wrong: an unfiltered echo makes it answer itself in a
loop, a delivery receipt makes it reply twice, and a millisecond timestamp read
as seconds puts the conversation in 1970 and reopens a messaging window that has
actually closed.
"""

from datetime import UTC, datetime

from src.channels.base_adapter import (
    KIND_DELIVERY,
    KIND_ECHO,
    KIND_MESSAGE,
    KIND_POSTBACK,
    KIND_READ,
    KIND_UNSUPPORTED,
)
from src.channels.meta.parser import parse_payload
from src.channels.models import CHANNEL_INSTAGRAM, CHANNEL_MESSENGER

PAGE_ID = "111222333"
SENDER_ID = "444555666"


def _payload(messaging: dict, obj: str = "page") -> dict:
    return {
        "object": obj,
        "entry": [{"id": PAGE_ID, "time": 1_756_000_000_000, "messaging": [messaging]}],
    }


def _text_event(**message) -> dict:
    return {
        "sender": {"id": SENDER_ID},
        "recipient": {"id": PAGE_ID},
        "timestamp": 1_756_000_000_000,
        "message": {"mid": "m_abc", **message},
    }


def test_text_message_is_actionable():
    events = parse_payload(_payload(_text_event(text="Giày size 42 còn không shop?")))

    assert len(events) == 1
    event = events[0]
    assert event.kind == KIND_MESSAGE
    assert event.is_actionable
    assert event.channel_type == CHANNEL_MESSENGER
    assert event.sender_id == SENDER_ID
    assert event.recipient_id == PAGE_ID
    assert event.text == "Giày size 42 còn không shop?"
    assert event.dedup_key == "m_abc"


def test_instagram_uses_the_same_shape_with_a_different_object():
    events = parse_payload(_payload(_text_event(text="hi"), obj="instagram"))

    assert events[0].channel_type == CHANNEL_INSTAGRAM
    assert events[0].kind == KIND_MESSAGE


def test_echo_is_not_actionable():
    """The single most expensive parser bug: the bot answering its own reply."""
    events = parse_payload(_payload(_text_event(text="Dạ còn ạ", is_echo=True)))

    assert events[0].kind == KIND_ECHO
    assert not events[0].is_actionable


def test_delivery_and_read_receipts_are_not_actionable():
    base = {"sender": {"id": SENDER_ID}, "recipient": {"id": PAGE_ID}, "timestamp": 1}

    delivery = parse_payload(_payload({**base, "delivery": {"mids": ["m_1"]}}))
    read = parse_payload(_payload({**base, "read": {"watermark": 1}}))

    assert delivery[0].kind == KIND_DELIVERY
    assert read[0].kind == KIND_READ
    assert not delivery[0].is_actionable
    assert not read[0].is_actionable


def test_postback_carries_the_payload_and_is_actionable():
    events = parse_payload(
        _payload(
            {
                "sender": {"id": SENDER_ID},
                "recipient": {"id": PAGE_ID},
                "timestamp": 1_756_000_000_000,
                "postback": {"title": "Mua ngay", "payload": "BUY_NOW"},
            }
        )
    )

    assert events[0].kind == KIND_POSTBACK
    assert events[0].text == "BUY_NOW"
    assert events[0].is_actionable


def test_postback_without_a_mid_still_gets_a_stable_dedup_key():
    """No `mid` must not mean no dedup — Meta retries postbacks too."""
    payload = _payload(
        {
            "sender": {"id": SENDER_ID},
            "recipient": {"id": PAGE_ID},
            "timestamp": 1_756_000_000_000,
            "postback": {"payload": "BUY_NOW"},
        }
    )

    first = parse_payload(payload)[0]
    second = parse_payload(payload)[0]

    assert first.dedup_key == second.dedup_key
    assert first.dedup_key != ""


def test_sticker_is_unsupported_rather_than_empty_text():
    events = parse_payload(
        _payload(_text_event(sticker_id=369239263222822, attachments=[{"type": "image"}]))
    )

    assert events[0].kind == KIND_UNSUPPORTED
    assert events[0].unsupported_type == "sticker"


def test_voice_note_is_unsupported_and_names_its_type():
    events = parse_payload(
        _payload(_text_event(attachments=[{"type": "audio", "payload": {"url": "https://x"}}]))
    )

    assert events[0].kind == KIND_UNSUPPORTED
    assert events[0].unsupported_type == "audio"


def test_text_wins_over_an_accompanying_attachment():
    events = parse_payload(
        _payload(_text_event(text="cái này giá bao nhiêu", attachments=[{"type": "image"}]))
    )

    assert events[0].kind == KIND_MESSAGE
    assert events[0].text == "cái này giá bao nhiêu"


def test_timestamps_are_read_as_milliseconds():
    events = parse_payload(_payload(_text_event(text="hi")))

    assert events[0].timestamp == datetime.fromtimestamp(1_756_000_000, tz=UTC)
    # The bug this guards: seconds-parsing lands in 1970 and silently reopens a
    # messaging window that has closed.
    assert events[0].timestamp.year > 2020


def test_unknown_object_is_dropped_rather_than_guessed():
    assert parse_payload({"object": "whatsapp", "entry": []}) == []


def test_malformed_entries_do_not_raise():
    payload = {"object": "page", "entry": ["not-a-dict", {"messaging": ["also-not-a-dict"]}]}
    assert parse_payload(payload) == []
