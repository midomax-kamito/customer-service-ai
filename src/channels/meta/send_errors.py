"""Reading a Meta API failure and deciding what to do about it.

Its own module because the DECISION is the interesting part, not the HTTP call:
Meta answers "your token expired", "you are outside the messaging window" and
"slow down" with the same shape, and treating them alike is how a bot burns its
whole retry budget on a call that can never succeed — or repeats a policy
violation three times.

Codes below are Meta's, kept as named constants so a `grep` for an error code
seen in the logs lands somewhere that explains it.
"""

import logging
import re
from typing import Any

import httpx

from src.channels.base_adapter import SendFailed

logger = logging.getLogger(__name__)

CODE_RATE_LIMIT = 613
CODE_TOO_MANY_CALLS = 4
CODE_ACCOUNT_LIMIT = 17
# 190 = invalid/expired access token. The channel is dead until someone
# re-authorises it, so this must reach an admin rather than a retry loop.
CODE_INVALID_TOKEN = 190
# 10 / 200 = permission or policy refusal (outside the window, missing scope).
CODE_PERMISSION = 10
CODE_PERMISSION_ALT = 200
# 100 is "invalid parameter" — what a retired message tag now returns.
CODE_INVALID_PARAMETER = 100

NON_RETRYABLE_CODES = frozenset(
    {CODE_INVALID_TOKEN, CODE_PERMISSION, CODE_PERMISSION_ALT, CODE_INVALID_PARAMETER}
)
RETRYABLE_CODES = frozenset({CODE_RATE_LIMIT, CODE_TOO_MANY_CALLS, CODE_ACCOUNT_LIMIT})

HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500


_TOKEN_IN_URL = re.compile(r"(access_token=)[^&\s'\"]+")
TOKEN_REDACTED = r"\1***"


def scrub_token(text: str) -> str:
    """Remove any `access_token=...` from a string before it is stored or shown.

    The Graph API takes the token as a query parameter, so it is in every URL we
    build. Exception text does not normally embed the URL — but `httpx` variants,
    proxies and future library versions all might, and `channel.last_error` is
    persisted AND rendered in the admin UI. A page token can send messages as the
    shop, so this scrubs at the boundary rather than trusting every producer
    upstream of it.
    """
    return _TOKEN_IN_URL.sub(TOKEN_REDACTED, text)


def json_or_empty(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {"data": data}


def classify(response: httpx.Response) -> SendFailed:
    """Turn a Meta error body into a decision about retrying."""
    error = (json_or_empty(response).get("error") or {}) if response.content else {}
    code = error.get("code")
    subcode = error.get("error_subcode")
    # Meta's own text: safe to log, it describes the API call and never echoes
    # the customer's words.
    message = str(error.get("message") or response.reason_phrase or "lỗi không rõ")

    if code in NON_RETRYABLE_CODES:
        retryable = False
    elif code in RETRYABLE_CODES or response.status_code == HTTP_TOO_MANY_REQUESTS:
        retryable = True
    else:
        retryable = response.status_code >= HTTP_SERVER_ERROR

    logger.error(
        "meta_api_error",
        extra={
            "status": response.status_code,
            "error_code": code,
            "error_subcode": subcode,
            "retryable": retryable,
        },
    )
    return SendFailed(
        f"Meta API {response.status_code}: {message}",
        retryable=retryable,
        error_code=code if isinstance(code, int) else None,
        error_subcode=subcode if isinstance(subcode, int) else None,
    )


def is_token_error(exc: SendFailed) -> bool:
    """An expired token disables the channel; it is not a message-level failure."""
    return exc.error_code == CODE_INVALID_TOKEN
