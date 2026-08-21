"""CORS on the widget surface is config-driven, so it gets tested as config.

The rule under test: an empty `limits.widget_allowed_origins` means same-origin
only. A misconfiguration must fail closed — an operator who clears the list gets
a locked door, never an open one.
"""

from sqlalchemy import select

from src.config.models import STATUS_PUBLISHED, AgentConfigVersion
from src.config.resolver import cache_key
from src.core.redis_client import get_redis
from tests.factories import build_config

SHOP = "https://shop.example.vn"
STRANGER = "https://evil.example.com"


async def publish_origins(session, origins: list[str]) -> None:
    version = await session.scalar(
        select(AgentConfigVersion).where(AgentConfigVersion.status == STATUS_PUBLISHED)
    )
    version.payload = build_config(**{"limits.widget_allowed_origins": origins}).model_dump(
        mode="json"
    )
    await session.commit()
    await get_redis().delete(cache_key(1))


async def test_an_allowed_origin_gets_the_header(client, seeded, session):
    await publish_origins(session, [SHOP])

    response = await client.post("/api/widget/session", json={}, headers={"Origin": SHOP})
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == SHOP
    # Credentials stay off: the widget uses a header token, never a cookie.
    assert "access-control-allow-credentials" not in response.headers
    assert response.headers["vary"] == "Origin"


async def test_an_unknown_origin_is_blocked(client, seeded, session):
    await publish_origins(session, [SHOP])

    response = await client.post("/api/widget/session", json={}, headers={"Origin": STRANGER})
    assert response.status_code == 403
    assert "access-control-allow-origin" not in response.headers


async def test_an_empty_list_means_same_origin_only(client, seeded, session):
    """Fail closed. The reference deployment needs no entry because it is same-origin."""
    await publish_origins(session, [])

    blocked = await client.post("/api/widget/session", json={}, headers={"Origin": SHOP})
    assert blocked.status_code == 403

    # No Origin header at all — a non-browser client — still works.
    assert (await client.post("/api/widget/session", json={})).status_code == 200


async def test_the_page_that_serves_the_widget_is_always_allowed(client, seeded, session):
    """Browsers send `Origin` on POST even same-origin.

    Found by opening `demo.html` for real: with an empty allow-list the widget's
    own host was being 403'd, because "no Origin header" is not what a
    same-origin POST looks like. The reference deployment serves the bundle and
    the API from one host, so this is the DEFAULT case, not an edge one.
    """
    await publish_origins(session, [])

    response = await client.post(
        "/api/widget/session", json={}, headers={"Origin": "http://test"}
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://test"


async def test_forwarded_scheme_is_honoured(client, seeded, session):
    """Behind Caddy the scope says http while the browser says https."""
    await publish_origins(session, [])

    response = await client.post(
        "/api/widget/session",
        json={},
        headers={"Origin": "https://test", "X-Forwarded-Proto": "https"},
    )
    assert response.status_code == 200


async def test_trailing_slash_and_case_still_match(client, seeded, session):
    """The two ways an operator types an origin that then never matches."""
    await publish_origins(session, ["HTTPS://Shop.Example.VN/"])

    response = await client.post("/api/widget/session", json={}, headers={"Origin": SHOP})
    assert response.status_code == 200


async def test_preflight_is_answered_without_the_route(client, seeded, session):
    await publish_origins(session, [SHOP])

    response = await client.request(
        "OPTIONS",
        "/api/widget/chat",
        headers={
            "Origin": SHOP,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "X-Widget-Session",
        },
    )
    assert response.status_code == 200
    assert "X-Widget-Session" in response.headers["access-control-allow-headers"]


async def test_cors_does_not_touch_admin_routes(client, seeded, session):
    """Only `/api/widget` is governed by this middleware."""
    await publish_origins(session, [SHOP])

    response = await client.get("/api/admin/kb/documents", headers={"Origin": STRANGER})
    # Rejected for the usual reason (no session), not silently CORS-approved.
    assert response.status_code == 401
    assert "access-control-allow-origin" not in response.headers
