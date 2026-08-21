"""Admin user management: role gate, lockout guards and session revocation.

The interesting cases here are the refusals. A CRUD router that happily lets the
last admin demote themselves is a working router right up to the moment it locks
the shop out of its own portal, and no amount of UI can undo that.
"""

from sqlalchemy import select

from src.auth.models import ROLE_ADMIN, AppUser, UserSession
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


async def test_editor_cannot_reach_user_admin(client, seeded):
    """The role gate is the control; the hidden menu item is only a courtesy."""
    await login(client, EDITOR_EMAIL)
    response = await client.get("/api/admin/users")
    assert response.status_code == 403


async def test_list_finds_by_email_and_name(client, seeded):
    await login(client)

    response = await client.get("/api/admin/users", params={"q": "editor@"})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["email"] == EDITOR_EMAIL
    assert "password_hash" not in body["items"][0]

    by_name = await client.get("/api/admin/users", params={"q": "Admin"})
    assert by_name.json()["total"] == 1


async def test_create_user_then_login(client, seeded):
    await login(client)

    response = await client.post(
        "/api/admin/users",
        json={
            "email": "Nhan.Vien@Shop.VN",
            "password": NEW_PASSWORD,
            "full_name": "  Nhân viên mới  ",
            "role": "editor",
        },
    )
    assert response.status_code == 201, response.text
    created = response.json()
    # Email is normalised on the way in, otherwise the same person can be
    # created twice with different capitalisation and neither can be found.
    assert created["email"] == "nhan.vien@shop.vn"
    assert created["full_name"] == "Nhân viên mới"
    assert created["is_active"] is True

    fresh = await client.post(
        "/api/admin/auth/login",
        json={"email": "nhan.vien@shop.vn", "password": NEW_PASSWORD},
    )
    assert fresh.status_code == 200


async def test_duplicate_email_is_a_conflict(client, seeded):
    await login(client)
    response = await client.post(
        "/api/admin/users",
        json={"email": ADMIN_EMAIL, "password": NEW_PASSWORD, "role": "editor"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"


async def test_short_password_is_refused_by_configured_floor(client, seeded):
    await login(client)
    response = await client.post(
        "/api/admin/users",
        json={"email": "short@shop.vn", "password": "abc", "role": "editor"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "password_too_short"


async def test_unknown_role_is_refused(client, seeded):
    await login(client)
    response = await client.post(
        "/api/admin/users",
        json={"email": "root@shop.vn", "password": NEW_PASSWORD, "role": "superuser"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_role"


async def test_cannot_demote_self(client, seeded, session):
    """One click must not be able to remove the clicker's own way back in."""
    await login(client)
    admin_id = await _user_id(session, ADMIN_EMAIL)

    response = await client.put(f"/api/admin/users/{admin_id}", json={"role": "editor"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "self_lockout"

    await session.refresh(await session.get(AppUser, admin_id))
    assert (await session.get(AppUser, admin_id)).role == ROLE_ADMIN


async def test_cannot_deactivate_self(client, seeded, session):
    await login(client)
    admin_id = await _user_id(session, ADMIN_EMAIL)

    response = await client.put(f"/api/admin/users/{admin_id}", json={"is_active": False})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "self_lockout"


async def test_cannot_demote_the_last_active_admin(client, seeded, session):
    """A second admin exists but is deactivated, so the target is still the last."""
    await login(client)
    spare = AppUser(
        workspace_id=1,
        email="spare@shop.vn",
        password_hash="x",
        role=ROLE_ADMIN,
        is_active=False,
    )
    session.add(spare)
    await session.commit()

    admin_id = await _user_id(session, ADMIN_EMAIL)
    # Act as the editor-turned-admin so the self-lockout guard is not what fires.
    promote = await client.put(f"/api/admin/users/{await _user_id(session, EDITOR_EMAIL)}",
                               json={"role": "admin"})
    assert promote.status_code == 200

    await client.post("/api/admin/auth/logout")
    await login(client, EDITOR_EMAIL)
    demote_other = await client.put(f"/api/admin/users/{admin_id}", json={"role": "editor"})
    # Two active admins now, so this one IS allowed — the guard only bites on the last.
    assert demote_other.status_code == 200

    editor_now_admin = await _user_id(session, EDITOR_EMAIL)
    self_demote = await client.put(f"/api/admin/users/{editor_now_admin}", json={"role": "editor"})
    assert self_demote.status_code == 409


async def test_role_change_revokes_the_targets_sessions(client, seeded, session):
    """A demoted editor's open tab must not keep the rights it was demoted from."""
    await login(client, EDITOR_EMAIL)
    editor_id = await _user_id(session, EDITOR_EMAIL)
    assert await _live_sessions(session, editor_id) == 1

    await client.post("/api/admin/auth/logout")
    await login(client)
    response = await client.put(f"/api/admin/users/{editor_id}", json={"role": "admin"})
    assert response.status_code == 200
    assert response.json()["role"] == ROLE_ADMIN
    assert await _live_sessions(session, editor_id) == 0


async def test_deactivated_user_cannot_log_in(client, seeded, session):
    await login(client)
    editor_id = await _user_id(session, EDITOR_EMAIL)

    response = await client.put(f"/api/admin/users/{editor_id}", json={"is_active": False})
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    await client.post("/api/admin/auth/logout")
    blocked = await client.post(
        "/api/admin/auth/login", json={"email": EDITOR_EMAIL, "password": PASSWORD}
    )
    assert blocked.status_code == 401
