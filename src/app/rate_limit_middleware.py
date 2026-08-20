"""Blanket per-IP throttle for every non-probe route.

Thresholds come from config (`limits.rate_limit_public_per_minute` and
`limits.rate_limit_admin_per_minute`), so tightening them under attack is a
config publish rather than a deploy.

Probes are exempt on purpose: throttling `/health` would make the orchestrator
believe the service is down precisely when it is busy.

Routes with a stricter, more specific limit (login) enforce their own on top of
this one; the two counters are independent by design.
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


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        if path in EXEMPT_PATHS:
            return await call_next(request)

        is_admin = path.startswith(ADMIN_PREFIX)
        async with SessionFactory() as session:
            limits = (await get_config_or_default(session)).limits

        limit = (
            limits.rate_limit_admin_per_minute if is_admin else limits.rate_limit_public_per_minute
        )
        scope = "admin" if is_admin else "public"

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
