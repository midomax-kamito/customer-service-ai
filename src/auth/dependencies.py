"""Authentication and authorisation dependencies.

Authorisation is enforced here, in the request path — never in the UI. The admin
SPA hiding a button is a convenience; this is the control.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.models import ROLE_ADMIN, ROLE_EDITOR, AppUser
from src.auth.service import resolve_session
from src.core.db import get_session
from src.core.errors import ForbiddenError, UnauthorizedError
from src.core.security import SESSION_COOKIE_NAME

# Higher number = more authority. Keeps role checks to one comparison.
_ROLE_RANK = {ROLE_EDITOR: 1, ROLE_ADMIN: 2}

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user(request: Request, session: SessionDep) -> AppUser:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise UnauthorizedError()

    user = await resolve_session(session, token)
    if user is None:
        raise UnauthorizedError("Phiên đăng nhập không hợp lệ hoặc đã hết hạn")
    return user


CurrentUser = Annotated[AppUser, Depends(get_current_user)]


def require_role(minimum: str) -> Callable[[AppUser], AppUser]:
    """Dependency factory: `Depends(require_role("admin"))`."""
    needed = _ROLE_RANK.get(minimum, 99)

    def _check(user: CurrentUser) -> AppUser:
        if _ROLE_RANK.get(user.role, 0) < needed:
            raise ForbiddenError(f"Chức năng này cần quyền {minimum}")
        return user

    return _check


RequireEditor = Annotated[AppUser, Depends(require_role(ROLE_EDITOR))]
RequireAdmin = Annotated[AppUser, Depends(require_role(ROLE_ADMIN))]
