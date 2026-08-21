"""`X-Hub-Signature-256` verification for the Meta webhook.

Thin on purpose — the constant-time compare lives in `core.security` and is
shared with SePay. What this module adds is the two things that are easy to get
wrong at the call site:

* the signature is computed over the **raw body**, before any JSON parsing (a
  re-serialised payload has different bytes and will never match), and
* a missing secret means REJECT, not "skip the check". A webhook that accepts
  unsigned traffic is a webhook anyone can post orders into.
"""

import logging

from src.app.settings import get_settings
from src.core.security import verify_hmac_sha256

logger = logging.getLogger(__name__)

SIGNATURE_HEADER = "x-hub-signature-256"


def verify_meta_signature(raw_body: bytes, provided: str) -> bool:
    """True when `provided` is a valid signature of `raw_body` under the app secret."""
    secret = get_settings().meta_app_secret
    if not secret:
        # Loud, because this is a misconfiguration that silently disables the
        # only thing standing between the endpoint and the open internet.
        logger.error("meta_app_secret_missing")
        return False
    return verify_hmac_sha256(secret, raw_body, provided)


def verify_challenge(mode: str, token: str) -> bool:
    """Subscription handshake check (`hub.mode` / `hub.verify_token`)."""
    expected = get_settings().meta_verify_token
    return bool(expected) and mode == "subscribe" and token == expected
