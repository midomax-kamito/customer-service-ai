"""Session token generation/hashing and webhook signature verification."""

import hashlib
import hmac
import secrets

SESSION_COOKIE_NAME = "sid"
_TOKEN_BYTES = 32


def new_session_token() -> str:
    """Raw token handed to the browser — never stored server-side."""
    return secrets.token_urlsafe(_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """What actually lands in `user_session.token_hash`.

    SHA-256 (not Argon2) on purpose: the token already has 256 bits of entropy,
    so it needs no work factor, and lookups happen on every request.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_hmac_sha256(secret: str, payload: bytes, provided: str) -> bool:
    """Verify a ``sha256=<hex>`` signature header in constant time.

    Used by the Meta webhook (X-Hub-Signature-256) and reusable for SePay.
    """
    if not secret or not provided:
        return False
    expected = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    candidate = provided.split("=", 1)[1] if "=" in provided else provided
    return hmac.compare_digest(expected, candidate)
