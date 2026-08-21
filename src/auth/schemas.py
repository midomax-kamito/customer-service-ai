"""Request and response shapes for the admin auth endpoints."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str | None = None
    role: str
    is_active: bool
    last_login_at: datetime | None = None


class LoginResponse(BaseModel):
    user: UserOut
    expires_at: datetime


class SessionUser(UserOut):
    """`/me`, which is the SPA's bootstrap call.

    It carries the workspace display timezone so every screen formats timestamps
    the same way (M23: one global zone, not the viewer's browser). Putting it
    here means one request instead of one per page — and no screen that quietly
    falls back to local time because it had nothing better.
    """

    timezone: str
