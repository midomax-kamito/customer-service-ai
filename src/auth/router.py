"""Admin authentication endpoints.

Login is throttled on two axes — source IP and target email — because a single
axis is trivially bypassed: rotating IPs defeats per-IP, and spraying one
password across many accounts defeats per-email.
"""

from fastapi import APIRouter, Request, Response, status

from src.admin_api.user_schemas import PasswordChange
from src.app.settings import get_settings
from src.auth.dependencies import CurrentUser, SessionDep
from src.auth.schemas import LoginRequest, LoginResponse, SessionUser, UserOut
from src.auth.service import (
    authenticate,
    create_session,
    enforce_password_policy,
    revoke_all_for_user,
    revoke_session,
)
from src.config.resolver import get_config_or_default
from src.core.errors import UnauthorizedError
from src.core.password import hash_password, verify_password
from src.core.rate_limit import client_ip, enforce
from src.core.security import SESSION_COOKIE_NAME

router = APIRouter(prefix="/api/admin/auth", tags=["auth"])


def _set_session_cookie(response: Response, token: str, max_age_seconds: int) -> None:
    settings = get_settings()
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.is_production,
        path="/",
    )


@router.post("/login", response_model=LoginResponse)
async def login(
    payload: LoginRequest, request: Request, response: Response, session: SessionDep
) -> LoginResponse:
    config = await get_config_or_default(session)
    limit = config.limits.rate_limit_login_per_minute

    # fail_closed: when Redis is down this route falls back to a strict
    # in-process limiter rather than losing brute-force protection entirely.
    await enforce("login:ip", client_ip(request), limit, fail_closed=True)
    await enforce("login:email", payload.email.lower(), limit, fail_closed=True)

    user = await authenticate(session, payload.email, payload.password)
    if user is None:
        # Identical message for unknown email and wrong password.
        raise UnauthorizedError("Email hoặc mật khẩu không đúng", code="invalid_credentials")

    token, user_session = await create_session(
        session,
        user,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    _set_session_cookie(response, token, get_settings().session_ttl_hours * 3600)
    return LoginResponse(user=UserOut.model_validate(user), expires_at=user_session.expires_at)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, response: Response, session: SessionDep) -> None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        # Server-side revoke, not just a cookie delete.
        await revoke_session(session, token)
    # Mutate the injected response so the Set-Cookie header survives the 204.
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")


@router.get("/me", response_model=SessionUser)
async def me(user: CurrentUser, session: SessionDep) -> SessionUser:
    config = await get_config_or_default(session)
    return SessionUser(
        **UserOut.model_validate(user).model_dump(), timezone=config.general.timezone
    )


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: PasswordChange, request: Request, user: CurrentUser, session: SessionDep
) -> Response:
    """Self-service password change, available to every role.

    The current password is required even though the caller already holds a
    valid session: otherwise an unattended open tab is enough to take the
    account away from its owner.

    Throttled on the user id because this endpoint verifies a password, which
    makes it an oracle for guessing the current one from inside a hijacked tab.
    """
    config = await get_config_or_default(session)
    await enforce("change-password", str(user.id), config.limits.rate_limit_login_per_minute,
                  fail_closed=True)

    if not verify_password(payload.current_password, user.password_hash):
        raise UnauthorizedError("Mật khẩu hiện tại không đúng", code="invalid_credentials")

    await enforce_password_policy(session, payload.new_password)
    user.password_hash = hash_password(payload.new_password)

    # Every other session dies; this one is kept alive so the operator is not
    # thrown to the login screen by their own successful action.
    await revoke_all_for_user(
        session, user.id, keep_token=request.cookies.get(SESSION_COOKIE_NAME)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
