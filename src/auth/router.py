"""Admin authentication endpoints.

Login is throttled on two axes — source IP and target email — because a single
axis is trivially bypassed: rotating IPs defeats per-IP, and spraying one
password across many accounts defeats per-email.
"""

from fastapi import APIRouter, Request, Response, status

from src.app.settings import get_settings
from src.auth.dependencies import CurrentUser, SessionDep
from src.auth.schemas import LoginRequest, LoginResponse, UserOut
from src.auth.service import authenticate, create_session, revoke_session
from src.config.resolver import get_config_or_default
from src.core.errors import UnauthorizedError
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


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
