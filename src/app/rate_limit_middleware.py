"""Blanket per-IP throttle for every non-probe route.

Thresholds come from config (`limits.rate_limit_public_per_minute` and
`limits.rate_limit_admin_per_minute`), so tightening them under attack is a
config publish rather than a deploy.

Probes are exempt on purpose: throttling `/health` would make the orchestrator
believe the service is down precisely when it is busy.

Routes with a stricter, more specific limit (login) enforce their own on top of
this one; the two counters are independent by design.

Provider webhooks get their own, far higher bucket. Sharing the public per-IP
limit would have throttled Meta itself: it delivers from a small pool of
addresses, and enough 429s in an hour make it unsubscribe the endpoint. Those
requests are authenticated by HMAC before anything happens, so the ceiling here
is about flooding, not about access.
"""

import logging

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from src.config.resolver import get_config_or_default
from src.core.db import SessionFactory
from src.core.rate_limit import check_limit, client_ip

logger = logging.getLogger(__name__)

EXEMPT_PATHS = frozenset({"/health", "/ready", "/docs", "/openapi.json"})
ADMIN_PREFIX = "/api/admin"
WEBHOOK_PREFIX = "/api/webhooks"


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if path in EXEMPT_PATHS:
            return await call_next(request)

        async with SessionFactory() as session:
            limits = (await get_config_or_default(session)).limits

        if path.startswith(WEBHOOK_PREFIX):
            scope, limit = "webhook", limits.rate_limit_webhook_per_minute
        elif path.startswith(ADMIN_PREFIX):
            scope, limit = "admin", limits.rate_limit_admin_per_minute
        else:
            scope, limit = "public", limits.rate_limit_public_per_minute

        if not await check_limit(scope, client_ip(request), limit):
            logger.warning("rate_limited", extra={"scope": scope, "path": path})
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "rate_limited",
                        "message": "Quá nhiều yêu cầu, thử lại sau",
                    }
                },
            )

        return await call_next(request)
