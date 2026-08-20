"""Channel admin DTOs.

Credentials are write-only across this boundary: the API accepts a secret and
never returns one, only whether it is set and its masked tail.
"""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChannelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    name: str
    external_id: str | None = None
    is_enabled: bool
    settings_json: dict[str, Any] | None = None
    daily_token_budget_override: int | None = None
    key_version: int
    created_at: datetime
    updated_at: datetime

    # Populated by the router, not mapped from the ORM object.
    has_credentials: bool = False
    credentials_hint: str = ""


class ChannelPage(BaseModel):
    items: list[ChannelOut]
    total: int
    page: int
    size: int


class ChannelCreate(BaseModel):
    type: str = Field(pattern="^(web|messenger|instagram|zalo|tiktok)$")
    name: str = Field(min_length=1, max_length=200)
    external_id: str | None = Field(None, max_length=120)
    is_enabled: bool = True
    settings_json: dict[str, Any] | None = None
    daily_token_budget_override: int | None = Field(None, ge=0)


class ChannelUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    external_id: str | None = Field(None, max_length=120)
    is_enabled: bool | None = None
    settings_json: dict[str, Any] | None = None
    daily_token_budget_override: int | None = Field(None, ge=0)


class ChannelCredentialsIn(BaseModel):
    """Opaque provider secret blob (page access token, app-scoped secrets, ...)."""

    credentials: str = Field(min_length=1)
