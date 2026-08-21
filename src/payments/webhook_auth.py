"""Who is allowed to tell us an order was paid.

This is the most dangerous surface in the project: anyone who gets past it can
mark any order paid, for free, forever. It is public — SePay has to reach it —
and it has no other authentication.

C5 — HMAC is the default and the only mode enabled out of the box. An API key
travels in a header and is replayable by anyone who sees it once; an HMAC over
the body also proves the body was not altered. `api_key` exists because SePay
supports it and some accounts are configured that way, but an admin has to turn
it on deliberately.

Comparison is constant time on EVERY branch. A branch that returns early on a
length mismatch leaks the secret's length.
"""

import hashlib
import hmac
import logging
import re

logger = logging.getLogger(__name__)

# SePay's format; the prefix is case-insensitive.
_APIKEY_PREFIX = re.compile(r"^apikey\s+", re.IGNORECASE)

MODE_HMAC = "hmac"
MODE_API_KEY = "api_key"
MODE_BOTH = "both"

VERDICT_OK = "ok"
VERDICT_UNAUTHORIZED = "unauthorized"
VERDICT_NOT_CONFIGURED = "not_configured"


def _secrets_equal(presented: str, expected: str) -> bool:
    """Constant-time comparison of two secrets of any length.

    `compare_digest` on raw strings leaks length; hashing first gives two 32-byte
    digests, so neither the length nor any prefix is observable from timing.
    """
    digest = lambda value: hashlib.sha256(value.encode("utf-8")).digest()  # noqa: E731
    return hmac.compare_digest(digest(presented), digest(expected))


def verify_api_key(authorization: str | None, secret: str) -> str:
    if not secret:
        # An unconfigured deployment rejects everything. It must never accept
        # everything.
        return VERDICT_NOT_CONFIGURED
    if not authorization:
        return VERDICT_UNAUTHORIZED
    trimmed = authorization.strip()
    if not _APIKEY_PREFIX.match(trimmed):
        return VERDICT_UNAUTHORIZED
    presented = _APIKEY_PREFIX.sub("", trimmed)
    if not presented:
        return VERDICT_UNAUTHORIZED
    return VERDICT_OK if _secrets_equal(presented, secret) else VERDICT_UNAUTHORIZED


def verify_hmac(body: bytes, signature: str | None, secret: str) -> str:
    """HMAC-SHA256 of the RAW body, hex or base64, with an optional algo prefix."""
    if not secret:
        return VERDICT_NOT_CONFIGURED
    if not signature:
        return VERDICT_UNAUTHORIZED

    presented = signature.strip()
    # Some senders prefix the algorithm ("sha256=abc..."); accept either form.
    if "=" in presented and presented.lower().startswith("sha256="):
        presented = presented.split("=", 1)[1]

    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return VERDICT_OK if _secrets_equal(presented.lower(), expected) else VERDICT_UNAUTHORIZED


def verify_request(
    *,
    mode: str,
    body: bytes,
    authorization: str | None,
    signature: str | None,
    secret: str,
) -> str:
    """Single entry point. Returns one of the VERDICT_* constants.

    In `both` mode either credential is enough — that is what "both supported"
    means to SePay, which sends one or the other, not both.
    """
    if mode == MODE_API_KEY:
        return verify_api_key(authorization, secret)
    if mode == MODE_HMAC:
        return verify_hmac(body, signature, secret)
    if mode == MODE_BOTH:
        for verdict in (
            verify_hmac(body, signature, secret),
            verify_api_key(authorization, secret),
        ):
            if verdict == VERDICT_OK:
                return VERDICT_OK
        return VERDICT_NOT_CONFIGURED if not secret else VERDICT_UNAUTHORIZED
    logger.error("sepay_unknown_auth_mode", extra={"mode": mode})
    return VERDICT_UNAUTHORIZED
