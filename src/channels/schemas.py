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

    # Phase 05 operational state. Surfaced so the Channels screen can warn about
    # an expiring token BEFORE a customer discovers it, rather than after.
    webhook_subscribed_at: datetime | None = None
    token_expires_at: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    # Whether `token_expires_at` is inside `channels.token_expiry_warning_days`.
    # Computed here rather than in the browser so the threshold stays a config
    # value the shop owns, not a constant baked into a JS bundle.
    token_expiring_soon: bool = False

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
    # Set by hand from the Channels screen: Meta reports a page token's lifetime
    # at issue time and never again, so the expiry has to be recorded by whoever
    # pasted the token in.
    token_expires_at: datetime | None = None
    external_id: str | None = Field(None, max_length=120)
    is_enabled: bool | None = None
    settings_json: dict[str, Any] | None = None
    daily_token_budget_override: int | None = Field(None, ge=0)


class ChannelCredentialsIn(BaseModel):
    """Opaque provider secret blob (page access token, app-scoped secrets, ...)."""

    credentials: str = Field(min_length=1)
