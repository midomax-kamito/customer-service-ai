"""Route inventory: every route reachable WITHOUT authentication must be one of
a fixed, justified set. This is the hardening gate — a new route that forgets
`RequireEditor`/`RequireAdmin` fails CI here instead of shipping quietly.

Classification is programmatic (walk `app.routes` + each route's dependency
graph), not a hand-maintained mirror of `router.py`, so it cannot drift from
what FastAPI will actually enforce at request time.
"""

from fastapi import FastAPI, Request
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from src.app.main import app
from src.app.middleware import BodySizeLimitMiddleware
from src.auth import dependencies as auth_deps
from src.core.errors import register_error_handlers

# Functions that, anywhere in a route's dependency tree, mean "this route
# requires a valid admin session". `require_role()` returns a fresh closure
# per call (`RequireEditor` / `RequireAdmin` are two such closures), so it is
# matched by qualname rather than identity.
_AUTH_ENTRYPOINT_MODULE = auth_deps.__name__


def _is_auth_dependency(call) -> bool:
    if call is None or getattr(call, "__module__", None) != _AUTH_ENTRYPOINT_MODULE:
        return False
    if call is auth_deps.get_current_user:
        return True
    # `require_role(...)`'s inner closure is named `_check` in every instance.
    return getattr(call, "__qualname__", "").endswith("require_role.<locals>._check")


def _requires_auth(dependant: Dependant) -> bool:
    """Recurse the FULL dependency tree — an auth check nested two levels down
    (a dependency that itself depends on `RequireAdmin`) still counts."""
    if _is_auth_dependency(dependant.call):
        return True
    return any(_requires_auth(sub) for sub in dependant.dependencies)


def _iter_app_api_routes():
    """Every `APIRoute` FastAPI will actually route to — i.e. everything mounted
    through `api_router`, at any nesting depth.

    Deliberately excludes:
    * `Mount`s (`/admin`, `/widget`) — these serve static files, not `APIRoute`
      endpoints, so they have no dependency graph to classify. They are static
      builds with no secrets to leak; auth there is a product decision (the
      SPA calls authenticated `/api/admin/*` for any real data), not a routing
      gate this test can express.
    * FastAPI's own `/docs`, `/openapi.json`, `/docs/oauth2-redirect` — plain
      `starlette.routing.Route`, not `APIRoute`, and already gated by
      `create_app()` itself: `docs_url`/`openapi_url` are `None` in production
      (`src/app/main.py`), so they do not exist there at all.
    """
    seen: list[APIRoute] = []

    def _walk(routes) -> None:
        for route in routes:
            if hasattr(route, "original_router"):
                _walk(route.original_router.routes)
            elif isinstance(route, APIRoute):
                seen.append(route)
            elif hasattr(route, "routes"):
                _walk(route.routes)

    _walk(app.routes)
    return seen


# (method, path) -> why this route is intentionally reachable without a session.
# A route not in this set is auth-checked programmatically instead (see the
# test below): being absent here is only a violation if the route ALSO turns
# out to require no auth.
PUBLIC_ROUTES: dict[tuple[str, str], str] = {
    ("GET", "/health"): "liveness probe, must answer even when the DB is down",
    ("GET", "/ready"): "readiness probe, orchestrator polls it pre-auth",
    ("POST", "/api/admin/auth/login"): "issues the session; cannot require one",
    ("POST", "/api/admin/auth/logout"): "revokes cookie-if-present; safe with no session",
    ("POST", "/api/widget/session"): "public embeddable widget, no admin cookie exists",
    ("POST", "/api/widget/chat"): "public widget chat, authenticated by its own session token",
    ("POST", "/api/widget/contact"): "public widget handoff form",
    ("POST", "/api/orders/lookup"): "public order lookup, gated by order-code+phone, not a login",
    ("POST", "/api/webhooks/sepay"): "payment provider webhook, HMAC-verified in the handler body",
    ("GET", "/api/webhooks/meta"): "Meta subscription handshake, verify-token gated",
    ("POST", "/api/webhooks/meta"): "Meta webhook delivery, HMAC-verified in the handler body",
    ("POST", "/api/webhooks/haravan"): "Haravan webhook delivery, HMAC-verified in the handler body",
}


def test_every_unauthenticated_route_is_an_explicitly_justified_one():
    routes = _iter_app_api_routes()
    assert routes, "route enumeration found nothing — classification is broken, not the app"

    unauthenticated = {
        (method, route.path)
        for route in routes
        for method in (route.methods or set()) - {"HEAD"}
        if not _requires_auth(route.dependant)
    }

    unexpected = unauthenticated - PUBLIC_ROUTES.keys()
    assert not unexpected, (
        f"New route(s) reachable with NO authentication and no justification: {unexpected}. "
        "Either add `RequireEditor`/`RequireAdmin` (or another auth dependency) to the "
        "route, or add it to `PUBLIC_ROUTES` in this file with a comment explaining why "
        "it is intentionally public."
    )

    missing = set(PUBLIC_ROUTES.keys()) - unauthenticated
    assert not missing, (
        f"Route(s) listed in PUBLIC_ROUTES but no longer public (or no longer exist): "
        f"{missing}. Update PUBLIC_ROUTES to match reality."
    )


def test_every_admin_api_route_requires_authentication():
    """The inverse check: everything under `/api/admin/*` that is not explicitly
    listed as public must resolve an auth dependency somewhere in its tree.
    Catches the common mistake of adding a new admin endpoint and forgetting
    `RequireEditor`/`RequireAdmin` on it specifically (rather than only on
    siblings in the same router).
    """
    for route in _iter_app_api_routes():
        if not route.path.startswith("/api/admin/"):
            continue
        methods = (route.methods or set()) - {"HEAD"}
        for method in methods:
            if (method, route.path) in PUBLIC_ROUTES:
                continue
            assert _requires_auth(route.dependant), (
                f"{method} {route.path} is under /api/admin/ but requires no authentication"
            )


# --- Request body size ceiling (phase-07 step 4) ---------------------------
#
# `BodySizeLimitMiddleware` lives in `src/app/middleware.py`, which this file
# also owns, so its tests are here rather than in a new file. A tiny probe app
# (a real `FastAPI` instance with the same `register_error_handlers` wired up
# as production) is used instead of the full `app` so the test can use a small
# `max_bytes` — proving the 413 path does not require multi-megabyte payloads
# to exercise, and keeping the suite fast.


def _probe_app(max_bytes: int) -> FastAPI:
    probe = FastAPI()
    register_error_handlers(probe)

    @probe.post("/echo")
    async def echo(request: Request) -> dict:
        body = await request.body()
        return {"bytes": len(body)}

    probe.add_middleware(BodySizeLimitMiddleware, max_bytes=max_bytes)
    return probe


async def _probe_client(max_bytes: int) -> AsyncClient:
    transport = ASGITransport(app=_probe_app(max_bytes))
    return AsyncClient(transport=transport, base_url="http://test")


async def test_body_within_the_ceiling_is_accepted():
    async with await _probe_client(max_bytes=100) as client:
        response = await client.post("/echo", content=b"x" * 50)

    assert response.status_code == 200
    assert response.json() == {"bytes": 50}


async def test_content_length_over_the_ceiling_is_rejected_with_413():
    """Rejected from the declared `Content-Length` alone — no body byte is read."""
    async with await _probe_client(max_bytes=10) as client:
        response = await client.post("/echo", content=b"x" * 50)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


async def test_chunked_body_over_the_ceiling_is_rejected_with_413():
    """No `Content-Length` at all (chunked transfer) — must be caught by the
    running byte count over streamed chunks instead."""

    async def chunks():
        for _ in range(5):
            yield b"x" * 20  # 100 bytes total, over the 10-byte ceiling

    async with await _probe_client(max_bytes=10) as client:
        response = await client.post("/echo", content=chunks())

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"


async def test_sse_style_streaming_response_is_not_touched():
    """The middleware only wraps the request-side `receive` — a streamed
    response (what every chat route in this API returns) must pass through
    unchanged."""
    from starlette.responses import StreamingResponse

    probe = FastAPI()
    register_error_handlers(probe)

    @probe.get("/stream")
    async def stream() -> StreamingResponse:
        async def gen():
            for chunk in (b"a", b"b", b"c"):
                yield chunk

        return StreamingResponse(gen(), media_type="text/plain")

    probe.add_middleware(BodySizeLimitMiddleware, max_bytes=10)
    transport = ASGITransport(app=probe)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/stream")

    assert response.status_code == 200
    assert response.text == "abc"
