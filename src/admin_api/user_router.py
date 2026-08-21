"""Admin user management. Every route here is `admin` only.

Three rules are enforced server-side and are the reason this file is not a
generic CRUD router:

1. **Nobody edits themselves into uselessness.** Demoting or deactivating your
   own account is refused. The alternative is an operator who clicks once and is
   locked out of the tool that could undo it.
2. **The last active admin is untouchable.** Not "warned about" — refused. A
   workspace with zero admins cannot create one, and recovery means a shell on
   the database server.
3. **Accounts are deactivated, never deleted.** `message.rated_by` is SET NULL on
   delete, so deleting a user silently detaches their ratings from a name; and
   `is_active=false` already stops every login and revokes every live session.

Whenever authority or credentials change, live sessions are revoked in the same
transaction. A demoted editor holding an open tab must not keep admin rights
until their cookie happens to expire.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import func, select

from src.admin_api.user_schemas import PasswordReset, UserCreate, UserPage, UserUpdate
from src.auth.dependencies import RequireAdmin, SessionDep
from src.auth.models import ROLE_ADMIN, ROLES, AppUser
from src.auth.schemas import UserOut
from src.auth.service import enforce_password_policy, revoke_all_for_user
from src.core.errors import AppError, ConflictError, NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params, paginate
from src.core.password import hash_password

router = APIRouter(prefix="/api/admin/users", tags=["users"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1
SORTABLE = {"id", "email", "role", "is_active", "created_at", "last_login_at"}


def _normalise_role(role: str) -> str:
    value = role.strip().lower()
    if value not in ROLES:
        raise AppError("invalid_role", f"Vai trò không hợp lệ: {role}", 422)
    return value


async def _get_user(session, user_id: int) -> AppUser:
    user = await session.get(AppUser, user_id)
    if user is None or user.workspace_id != DEFAULT_WORKSPACE_ID:
        raise NotFoundError("Không tìm thấy người dùng")
    return user


async def _count_other_active_admins(session, user_id: int) -> int:
    stmt = select(func.count()).where(
        AppUser.workspace_id == DEFAULT_WORKSPACE_ID,
        AppUser.role == ROLE_ADMIN,
        AppUser.is_active.is_(True),
        AppUser.id != user_id,
    )
    return int((await session.execute(stmt)).scalar_one())


async def _guard_authority_loss(session, target: AppUser, actor: AppUser) -> None:
    """Refuse an edit that removes the last route back into the admin portal."""
    if target.id == actor.id:
        raise ConflictError(
            "Không thể tự hạ quyền hoặc tự khoá tài khoản của mình", code="self_lockout"
        )
    if target.role == ROLE_ADMIN and await _count_other_active_admins(session, target.id) == 0:
        raise ConflictError(
            "Đây là quản trị viên hoạt động cuối cùng — hãy cấp quyền admin cho người khác trước",
            code="last_admin",
        )


@router.get("", response_model=UserPage)
async def list_users(session: SessionDep, params: PageDep, _: RequireAdmin) -> UserPage:
    stmt = select(AppUser).where(AppUser.workspace_id == DEFAULT_WORKSPACE_ID)
    if params.q:
        pattern = f"%{params.q.strip()}%"
        stmt = stmt.where(AppUser.email.ilike(pattern) | AppUser.full_name.ilike(pattern))
    stmt = apply_sort(stmt, AppUser, params.sort, allowed=SORTABLE, default="id")

    rows, total = await paginate(session, stmt, params)
    return UserPage(
        items=[UserOut.model_validate(row) for row in rows],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, session: SessionDep, _: RequireAdmin) -> UserOut:
    email = body.email.lower().strip()
    role = _normalise_role(body.role)
    await enforce_password_policy(session, body.password)

    existing = (
        await session.execute(select(AppUser.id).where(AppUser.email == email))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("Email này đã được dùng", code="email_taken")

    user = AppUser(
        email=email,
        password_hash=hash_password(body.password),
        full_name=(body.full_name or "").strip() or None,
        role=role,
        workspace_id=DEFAULT_WORKSPACE_ID,
    )
    session.add(user)
    await session.flush()
    return UserOut.model_validate(user)


@router.put("/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int, body: UserUpdate, session: SessionDep, actor: RequireAdmin
) -> UserOut:
    user = await _get_user(session, user_id)
    new_role = _normalise_role(body.role) if body.role is not None else user.role

    deactivating = body.is_active is False and user.is_active
    demoting = new_role != user.role and new_role != ROLE_ADMIN
    if deactivating or demoting:
        await _guard_authority_loss(session, user, actor)

    if body.full_name is not None:
        user.full_name = body.full_name.strip() or None
    if body.is_active is not None:
        user.is_active = body.is_active
    role_changed = new_role != user.role
    user.role = new_role

    # Any change to authority invalidates what an open tab is allowed to do —
    # including a promotion, so the new rights come with a fresh login rather
    # than appearing mid-session.
    if role_changed or deactivating:
        await revoke_all_for_user(session, user.id)

    await session.flush()
    return UserOut.model_validate(user)


@router.post("/{user_id}/password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password(
    user_id: int, body: PasswordReset, session: SessionDep, _: RequireAdmin
) -> Response:
    user = await _get_user(session, user_id)
    await enforce_password_policy(session, body.password)

    user.password_hash = hash_password(body.password)
    # The point of a reset is usually that the account is compromised, so the
    # sessions opened with the old password must die with it — including the
    # admin's own other tabs when they reset themselves.
    await revoke_all_for_user(session, user.id)
    await session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
