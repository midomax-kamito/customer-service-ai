"""Login, session lifetime and role enforcement."""

from sqlalchemy import select

from src.auth.models import UserSession
from src.auth.service import resolve_session
from src.core.security import SESSION_COOKIE_NAME, hash_session_token
from src.core.time_utils import utc_now
from tests.conftest import ADMIN_EMAIL, EDITOR_EMAIL, PASSWORD, login


async def test_login_sets_httponly_cookie(client, seeded):
    response = await client.post(
        "/api/admin/auth/login", json={"email": ADMIN_EMAIL, "password": PASSWORD}
    )

    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"
    cookie_header = response.headers["set-cookie"]
    assert "HttpOnly" in cookie_header
    assert "SameSite=lax" in cookie_header.replace("samesite", "SameSite")


async def test_login_rejects_wrong_password_without_leaking(client, seeded):
    response = await client.post(
        "/api/admin/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong"}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_unknown_email_gives_the_same_answer(client, seeded):
    response = await client.post(
        "/api/admin/auth/login", json={"email": "nobody@shop.vn", "password": PASSWORD}
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_raw_token_is_never_stored(client, seeded, session):
    await login(client)
    token = client.cookies[SESSION_COOKIE_NAME]

    stored = (await session.execute(select(UserSession))).scalars().all()

    assert len(stored) == 1
    assert stored[0].token_hash == hash_session_token(token)
    assert token not in stored[0].token_hash


async def test_me_requires_a_session(client, seeded):
    response = await client.get("/api/admin/auth/me")
    assert response.status_code == 401


async def test_me_returns_the_logged_in_user(client, seeded):
    await login(client, EDITOR_EMAIL)

    response = await client.get("/api/admin/auth/me")

    assert response.status_code == 200
    assert response.json()["email"] == EDITOR_EMAIL


async def test_logout_revokes_server_side(client, seeded):
    await login(client)

    assert (await client.post("/api/admin/auth/logout")).status_code == 204
    assert (await client.get("/api/admin/auth/me")).status_code == 401


async def test_expired_session_is_rejected(client, seeded, session):
    await login(client)
    token = client.cookies[SESSION_COOKIE_NAME]

    row = (await session.execute(select(UserSession))).scalar_one()
    row.expires_at = utc_now()
    await session.commit()

    assert await resolve_session(session, token) is None
    assert (await client.get("/api/admin/auth/me")).status_code == 401


async def test_editor_cannot_reach_admin_only_routes(client, seeded):
    await login(client, EDITOR_EMAIL)

    response = await client.post(
        "/api/admin/channels",
        json={"type": "messenger", "name": "Page", "external_id": "page-1"},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_admin_can_create_a_channel(client, seeded):
    await login(client)

    response = await client.post(
        "/api/admin/channels",
        json={"type": "messenger", "name": "Page", "external_id": "page-1"},
    )

    assert response.status_code == 201, response.text
    assert response.json()["has_credentials"] is False


async def test_login_throttle_eventually_returns_429(client, seeded, frozen_rate_limit_window):
    """Default limit is 5/minute per IP and per email (`limits.rate_limit_login_per_minute`)."""
    statuses = []
    for _ in range(7):
        response = await client.post(
            "/api/admin/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong"}
        )
        statuses.append(response.status_code)

    assert 429 in statuses
