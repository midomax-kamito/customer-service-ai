"""Login, logout and session lookup.

Sessions are server-side rows: logging out revokes the row, so a stolen cookie
stops working immediately instead of merely disappearing from one browser.
"""

import logging

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.app.settings import get_settings
from src.auth.models import AppUser, UserSession
from src.core.errors import AppError
from src.core.password import hash_password, needs_rehash, verify_password
from src.core.security import hash_session_token, new_session_token
from src.core.time_utils import utc_in, utc_now

logger = logging.getLogger(__name__)


async def enforce_password_policy(session: AsyncSession, password: str) -> None:
    """Reject a password shorter than the configured floor.

    The floor lives in `limits.admin_password_min_length`, not in a constant
    here: it is shop policy, and tightening it should not need a deploy.
    """
    from src.config.resolver import get_config_or_default

    config = await get_config_or_default(session)
    minimum = config.limits.admin_password_min_length
    if len(password) < minimum:
        raise AppError("password_too_short", f"Mật khẩu phải có ít nhất {minimum} ký tự", 422)


async def authenticate(session: AsyncSession, email: str, password: str) -> AppUser | None:
    """Return the user when credentials match, else None.

    The password check runs even for unknown emails (see `core.password`), so the
    response time does not disclose which accounts exist.
    """
    stmt = select(AppUser).where(AppUser.email == email.lower().strip())
    user = (await session.execute(stmt)).scalar_one_or_none()

    if not verify_password(password, user.password_hash if user else None):
        return None
    if user is None or not user.is_active:
        return None

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    user.last_login_at = utc_now()
    return user


async def create_session(
    session: AsyncSession, user: AppUser, *, ip: str | None = None, user_agent: str | None = None
) -> tuple[str, UserSession]:
    """Issue a session. Returns the raw token (cookie value) and the stored row."""
    token = new_session_token()
    row = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(token),
        expires_at=utc_in(hours=get_settings().session_ttl_hours),
        ip=ip,
        user_agent=(user_agent or "")[:500] or None,
    )
    session.add(row)
    await session.flush()
    return token, row


async def resolve_session(session: AsyncSession, token: str) -> AppUser | None:
    """Look up the live user behind a cookie value, or None."""
    stmt = (
        select(UserSession, AppUser)
        .join(AppUser, AppUser.id == UserSession.user_id)
        .where(UserSession.token_hash == hash_session_token(token))
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        return None

    user_session, user = row
    if user_session.revoked_at is not None:
        return None
    if user_session.expires_at <= utc_now():
        return None
    if not user.is_active:
        return None
    return user


async def revoke_session(session: AsyncSession, token: str) -> None:
    await session.execute(
        update(UserSession)
        .where(
            UserSession.token_hash == hash_session_token(token), UserSession.revoked_at.is_(None)
        )
        .values(revoked_at=utc_now())
    )


async def revoke_all_for_user(
    session: AsyncSession, user_id: int, *, keep_token: str | None = None
) -> None:
    """Used when a password changes, a role changes or an account is disabled.

    `keep_token` spares one live cookie. It exists for the self-service password
    change: every other session must die, but throwing the operator to the login
    screen as the reward for rotating their own password teaches them not to.
    """
    stmt = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if keep_token is not None:
        stmt = stmt.where(UserSession.token_hash != hash_session_token(keep_token))
    await session.execute(stmt.values(revoked_at=utc_now()))


async def purge_expired_sessions(session: AsyncSession) -> int:
    """Housekeeping for the scheduler: drop rows that can no longer authenticate."""
    from sqlalchemy import delete

    result = await session.execute(delete(UserSession).where(UserSession.expires_at < utc_now()))
    return result.rowcount or 0
