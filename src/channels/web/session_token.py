"""Signed, self-contained session tokens for the public widget.

Why not a database row like the admin session? Because the widget has no login
and no user. What it needs is proof that THIS browser was handed THIS
conversation by us — nothing else. A signed token gives exactly that with no
storage and no lookup, and it expires on its own.

Format (URL-safe, cookie-free, header-friendly):

    base64url(payload_json) . base64url(hmac_sha256(payload_json))

The payload names the conversation, so a customer cannot read someone else's
chat by editing an id: changing the id invalidates the signature, and the
signature is checked in constant time. `exp` is a UTC unix timestamp; the TTL
behind it is `limits.widget_session_ttl_minutes`, a config value.

The key is `APP_SECRET_KEY` from the environment — a secret, so it belongs there
and never in the config payload an admin can read.
"""

import base64
import binascii
import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass

from src.app.settings import get_settings
from src.core.time_utils import utc_now

SEPARATOR = "."


class InvalidSessionToken(Exception):
    """Malformed, forged or expired. Callers must not distinguish the three:
    telling an attacker WHICH of those failed is free information."""


@dataclass(frozen=True, slots=True)
class WidgetSession:
    conversation_id: uuid.UUID
    channel_id: int
    expires_at: int


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    # base64 wants the padding back; the token drops it to stay URL-clean.
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload: bytes, secret: str) -> str:
    return _b64encode(hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).digest())


def issue(conversation_id: uuid.UUID, channel_id: int, ttl_minutes: int) -> str:
    """Mint a token valid for `ttl_minutes` from now."""
    expires_at = int(utc_now().timestamp()) + ttl_minutes * 60
    payload = json.dumps(
        {"cid": str(conversation_id), "chid": channel_id, "exp": expires_at},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return f"{_b64encode(payload)}{SEPARATOR}{_sign(payload, get_settings().app_secret_key)}"


def verify(token: str) -> WidgetSession:
    """Parse and authenticate a token, or raise `InvalidSessionToken`.

    Order matters: the signature is checked BEFORE the payload is trusted for
    anything, including its own expiry.
    """
    if not token or SEPARATOR not in token:
        raise InvalidSessionToken("Phiên không hợp lệ")

    encoded_payload, _, signature = token.partition(SEPARATOR)
    try:
        payload = _b64decode(encoded_payload)
    except (binascii.Error, ValueError) as exc:
        raise InvalidSessionToken("Phiên không hợp lệ") from exc

    if not hmac.compare_digest(_sign(payload, get_settings().app_secret_key), signature):
        raise InvalidSessionToken("Phiên không hợp lệ")

    try:
        data = json.loads(payload)
        session = WidgetSession(
            conversation_id=uuid.UUID(data["cid"]),
            channel_id=int(data["chid"]),
            expires_at=int(data["exp"]),
        )
    except (ValueError, KeyError, TypeError) as exc:
        raise InvalidSessionToken("Phiên không hợp lệ") from exc

    if session.expires_at <= int(utc_now().timestamp()):
        raise InvalidSessionToken("Phiên đã hết hạn")
    return session
