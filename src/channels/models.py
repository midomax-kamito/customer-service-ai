"""Workspace and channel records.

A "channel" is one inbound surface: the web widget, a Facebook Page, an
Instagram account. Provider credentials live here but encrypted (MultiFernet),
with `key_version` recording which key ring position produced the blob so that
rotation can find the stragglers.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.base_model import Base, TimestampMixin, WorkspaceMixin

CHANNEL_WEB = "web"
CHANNEL_MESSENGER = "messenger"
CHANNEL_INSTAGRAM = "instagram"
CHANNEL_ZALO = "zalo"
CHANNEL_TIKTOK = "tiktok"
# C2: two synthetic surfaces. They are channel TYPES rather than a flag on the
# web channel so the budget guard reads a separate `channel_daily_usage` row and
# a runaway preview cannot spend a real customer's daily allowance.
CHANNEL_PREVIEW = "preview"
CHANNEL_SCENARIO = "scenario"
CHANNEL_TYPES = (
    CHANNEL_WEB,
    CHANNEL_MESSENGER,
    CHANNEL_INSTAGRAM,
    CHANNEL_ZALO,
    CHANNEL_TIKTOK,
    CHANNEL_PREVIEW,
    CHANNEL_SCENARIO,
)
SANDBOX_CHANNEL_TYPES = frozenset({CHANNEL_PREVIEW, CHANNEL_SCENARIO})

_CHANNEL_TYPE_SQL = (
    "type IN ('web','messenger','instagram','zalo','tiktok','preview','scenario')"
)


class Workspace(Base, TimestampMixin):
    """Tenant root. Seeded with a single row (id=1).

    M23: intentionally has NO timezone column — display timezone is one global
    value in config (`general.timezone`), read through `core.time_utils`.
    """

    __tablename__ = "workspace"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class Channel(Base, TimestampMixin, WorkspaceMixin):
    __tablename__ = "channel"
    __table_args__ = (
        UniqueConstraint("type", "external_id", name="uq_channel_type_external"),
        CheckConstraint(_CHANNEL_TYPE_SQL, name="ck_channel_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    # Page id / IG account id. NULL for the built-in web widget.
    external_id: Mapped[str | None] = mapped_column(String(120))
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    credentials_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_version: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default="1"
    )
    settings_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # Per-channel override of budget.daily_token_budget_default; NULL = use config.
    daily_token_budget_override: Mapped[int | None] = mapped_column(Integer)

    # Phase 05 operational state. All three exist so an operator can see a
    # channel going bad BEFORE customers do: a page token that expires silently
    # is the single most likely way this integration dies in production.
    webhook_subscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Last provider error. Written when the Send API rejects us, cleared by a
    # successful connection check. Passed through `send_errors.scrub_token`
    # first: this column is rendered in the admin UI, and the Graph API keeps
    # the page token in the query string of every URL.
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
