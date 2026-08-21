"""Password changes: the self-service route and the admin reset.

Both revoke sessions, and both are refused below the configured floor. The one
case worth stating out loud is that rotating your OWN password keeps you logged
in — the alternative trains operators not to rotate it.
"""

import pytest
from sqlalchemy import select

from src.auth.models import ROLE_ADMIN, ROLE_EDITOR, AppUser, UserSession
from tests.conftest import ADMIN_EMAIL, EDITOR_EMAIL, PASSWORD, login

NEW_PASSWORD = "another-long-password-9"


async def _user_id(session, email: str) -> int:
    return await session.scalar(select(AppUser.id).where(AppUser.email == email))


async def _live_sessions(session, user_id: int) -> int:
    rows = await session.execute(
        select(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
    )
    return len(rows.scalars().all())


async def test_admin_reset_password_kills_old_sessions(client, seeded, session):
    await login(client, EDITOR_EMAIL)
    editor_id = await _user_id(session, EDITOR_EMAIL)
    await client.post("/api/admin/auth/logout")

    await login(client)
    response = await client.post(
        f"/api/admin/users/{editor_id}/password", json={"password": NEW_PASSWORD}
    )
    assert response.status_code == 204
    assert await _live_sessions(session, editor_id) == 0

    old = await client.post(
        "/api/admin/auth/login", json={"email": EDITOR_EMAIL, "password": PASSWORD}
    )
    assert old.status_code == 401


async def test_self_change_password_needs_the_current_one(client, seeded):
    await login(client, EDITOR_EMAIL)

    wrong = await client.post(
        "/api/admin/auth/change-password",
        json={"current_password": "not-it-at-all", "new_password": NEW_PASSWORD},
    )
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_credentials"


async def test_self_change_password_keeps_the_caller_logged_in(client, seeded, session):
    """Rotating your own password must not throw you at the login screen."""
    await login(client, EDITOR_EMAIL)
    editor_id = await _user_id(session, EDITOR_EMAIL)

    response = await client.post(
        "/api/admin/auth/change-password",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 204

    still_in = await client.get("/api/admin/auth/me")
    assert still_in.status_code == 200
    assert await _live_sessions(session, editor_id) == 1

    await client.post("/api/admin/auth/logout")
    with_new = await client.post(
        "/api/admin/auth/login", json={"email": EDITOR_EMAIL, "password": NEW_PASSWORD}
    )
    assert with_new.status_code == 200


@pytest.mark.parametrize("role", [ROLE_ADMIN, ROLE_EDITOR])
async def test_change_password_respects_the_configured_floor(client, seeded, role):
    await login(client, ADMIN_EMAIL if role == ROLE_ADMIN else EDITOR_EMAIL)
    response = await client.post(
        "/api/admin/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "short"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "password_too_short"
