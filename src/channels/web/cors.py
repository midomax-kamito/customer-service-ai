"""CORS for the public widget routes — driven by config, not by boot-time settings.

`CORSMiddleware` takes its origin list once, when the app is built. The allowed
origins for the widget are a business value (`limits.widget_allowed_origins`),
so an operator must be able to add a shop domain by publishing a config, not by
redeploying. That is why this is a small purpose-built middleware instead.

Two deliberate choices:

* **Credentials are OFF.** The widget authenticates with a bearer-style session
  token in a header, never a cookie, so `Access-Control-Allow-Credentials` would
  only widen the surface. An admin cookie can therefore never be replayed from a
  shop page.
* **An empty allow-list means same-origin only.** The reference deployment serves
  the widget and the API from one host, so no entry is needed there — and an
  operator who empties the list gets a closed door, not an open one.

Same-origin needs an explicit check rather than relying on the header's absence:
browsers send `Origin` on POST even when the page and the API share an origin.
Trusting "no Origin header" alone would 403 the shop's own page — found by
opening `demo.html` for real on 2026-08-21, not by the unit tests, which is why
`_is_self` exists.
"""

import logging

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from src.config.resolver import get_config_or_default
from src.core.db import SessionFactory

logger = logging.getLogger(__name__)

WIDGET_PATH_PREFIX = "/api/widget"
ALLOWED_METHODS = "GET, POST, OPTIONS"
ALLOWED_HEADERS = "Content-Type, X-Widget-Session"
PREFLIGHT_MAX_AGE = "600"


async def allowed_origins() -> list[str]:
    async with SessionFactory() as session:
        config = await get_config_or_default(session)
        return config.limits.widget_allowed_origins


def _normalise(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def _is_self(request: Request) -> str:
    """This deployment's own origin, as the browser would spell it.

    `Host` plus the forwarded scheme, because behind Caddy the ASGI scope says
    `http` while the browser says `https` — comparing against `request.url`
    alone would reject the shop's own page in production and pass in dev.
    """
    host = request.headers.get("host", "")
    forwarded = request.headers.get("x-forwarded-proto", "")
    scheme = (forwarded.split(",")[0].strip() or request.url.scheme).lower()
    return f"{scheme}://{host}".lower()


def _matches(origin: str, allowed: list[str], request: Request) -> bool:
    candidate = _normalise(origin)
    return candidate == _is_self(request) or candidate in allowed


class WidgetCorsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if not request.url.path.startswith(WIDGET_PATH_PREFIX):
            return await call_next(request)

        origin = request.headers.get("origin")
        # No Origin header at all: a non-browser client (curl, a server-side
        # call). There is nothing to grant and nothing to block — the session
        # token is what protects the endpoint; CORS only decides which PAGES may
        # call it.
        if not origin:
            return await call_next(request)

        permitted = _matches(origin, await allowed_origins(), request)

        if request.method == "OPTIONS":
            # Answer the preflight ourselves; the route never sees it.
            response: Response = PlainTextResponse("", status_code=200 if permitted else 403)
        else:
            if not permitted:
                logger.warning("widget_cors_rejected", extra={"origin": origin})
                return PlainTextResponse("Origin không được phép", status_code=403)
            response = await call_next(request)

        if permitted:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = ALLOWED_METHODS
            response.headers["Access-Control-Allow-Headers"] = ALLOWED_HEADERS
            response.headers["Access-Control-Max-Age"] = PREFLIGHT_MAX_AGE
            # Caches must not serve one shop's response to another shop's page.
            response.headers["Vary"] = "Origin"
        return response
