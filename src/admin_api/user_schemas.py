"""Request/response shapes for admin user management.

The password floor is NOT written here as a literal. It comes from
`limits.admin_password_min_length` so the shop can tighten it without a deploy,
which is why every password field is validated in the router against the
resolved config rather than by a `min_length=` on the model.
"""

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from src.auth.models import ROLES
from src.auth.schemas import UserOut
from src.core.pagination import Page

# `Literal` over the tuple is not expressible here without duplicating it, so the
# router validates against `ROLES` — one source of truth with the CHECK
# constraint in `app_user`.
ROLE_VALUES = ROLES


class UserModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserCreate(UserModel):
    email: EmailStr
    # Upper bound only: bcrypt truncates past 72 bytes, so anything longer is a
    # password the user believes in and the hash never sees.
    password: str = Field(max_length=72)
    full_name: str | None = Field(default=None, max_length=255)
    role: str = "editor"


class UserUpdate(UserModel):
    """Every field optional: a PUT that only flips `is_active` is the common case.

    Email is absent on purpose. It is the login identity and it is what the
    session, the audit trail and `rated_by` all read back as "who did this";
    letting it be edited quietly rewrites history. A wrong email is a new
    account plus a deactivation.
    """

    full_name: str | None = Field(default=None, max_length=255)
    role: str | None = None
    is_active: bool | None = None


class PasswordReset(UserModel):
    """Admin resetting someone else's password — no current password to know."""

    password: str = Field(max_length=72)


class PasswordChange(UserModel):
    """Self-service change. The current password is required even though the
    caller is already authenticated: a session left open on an unlocked laptop
    must not be enough to lock the real owner out."""

    current_password: str = Field(max_length=72)
    new_password: str = Field(max_length=72)


UserPage = Page[UserOut]
