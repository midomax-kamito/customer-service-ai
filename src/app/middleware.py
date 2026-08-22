"""Request correlation, timing, baseline security headers, and a body-size cap."""

import logging
import os
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.app.metrics import record_request
from src.core.errors import AppError
from src.core.logging import request_id_var

logger = logging.getLogger("src.app.request")

REQUEST_ID_HEADER = "X-Request-ID"

# `X-Frame-Options: DENY` is set here for the admin surface. The embeddable web
# widget (Phase 04) is served from its own routes and opts out explicitly.
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
}


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        # Honour an upstream id so a trace survives the reverse proxy hop.
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()

        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)

        duration_ms = int((time.perf_counter() - started) * 1000)
        response.headers[REQUEST_ID_HEADER] = request_id
        for header, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        # Feeds `GET /api/admin/metrics` (`src/app/metrics.py`) — this is the
        # only place that sees every response, so it is the only place that can
        # populate those counters honestly.
        record_request(response.status_code, duration_ms)

        # Path only — query strings can carry customer data.
        logger.info(
            "http_request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
                "request_id": request_id,
            },
        )
        return response


# Not a business value (see `src/config/sections.py` `LimitsConfig` — thresholds
# there are things a shop operator would ever tune from the admin UI). This is
# an infrastructure safety ceiling nobody customer-facing should be adjusting,
# so a plain env override is enough; wiring it through the config engine would
# add a DB round trip to a check whose whole point is to run before any request
# work happens. Every route on this API is JSON-only (no file uploads exist in
# this codebase today), so 5 MiB comfortably covers the largest legitimate
# payload — `limits.max_message_chars` caps at 20000 chars — with headroom.
DEFAULT_MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_BODY_BYTES = int(os.getenv("MAX_REQUEST_BODY_BYTES", str(DEFAULT_MAX_BODY_BYTES)))


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers") or ():
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


def _too_large_response(status_code: int = 413) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": "payload_too_large",
                "message": "Nội dung yêu cầu quá lớn",
            }
        },
    )


class BodySizeLimitMiddleware:
    """Reject a request body over `MAX_BODY_BYTES` with HTTP 413.

    Deliberately a plain ASGI callable, not `BaseHTTPMiddleware`: enforcing the
    ceiling on a chunked body with no `Content-Length` means inspecting bytes
    as they stream in, which requires wrapping `receive` directly. `dispatch()`
    hands the downstream app a `Request` built on top of the *original* receive
    channel with no seam for that.

    Two checks, because either one alone has a hole:

    * `Content-Length`, when the client sends one — rejected before a single
      body byte is read, so an announced flood costs nothing.
    * A running byte count over every `http.request` message — covers chunked
      transfer-encoding (no length is ever announced) and a `Content-Length`
      that undersells the real body.

    Only the request side is touched (`receive`, never `send`), so a streamed
    SSE response — which this API depends on for chat — is untouched.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared = _content_length(scope)
        if declared is not None and declared > self.max_bytes:
            await _too_large_response()(scope, receive, send)
            return

        seen = 0

        async def limited_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    # Raised from inside the downstream app's own await chain
                    # (it is the caller of `receive()`), so it reaches
                    # `ExceptionMiddleware` and gets the standard error envelope
                    # from `register_error_handlers` — not a bare ASGI 500.
                    raise AppError("payload_too_large", "Nội dung yêu cầu quá lớn", 413)
            return message

        await self.app(scope, limited_receive, send)
