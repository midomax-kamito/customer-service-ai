"""Versioned agent configuration and its append-only audit trail.

The whole runtime behaviour of the bot (prompt, thresholds, model id, prices,
budgets) lives in `agent_config_version.payload`. Publishing is a state change on
a version row, never an in-place edit, so history stays immutable and rollback is
"clone and publish", not "undo".
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.base_model import Base, TimestampMixin, WorkspaceMixin
from src.core.time_utils import utc_now

STATUS_DRAFT = "draft"
STATUS_PUBLISHED = "published"
STATUS_ARCHIVED = "archived"

ACTION_CREATE_DRAFT = "create_draft"
ACTION_UPDATE_DRAFT = "update_draft"
ACTION_PUBLISH = "publish"
ACTION_ROLLBACK = "rollback"


class AgentConfigVersion(Base, TimestampMixin, WorkspaceMixin):
    __tablename__ = "agent_config_version"
    __table_args__ = (
        UniqueConstraint("workspace_id", "version_no", name="uq_config_version_no"),
        CheckConstraint("status IN ('draft','published','archived')", name="ck_config_status"),
        # At most one published version per workspace — enforced in the database,
        # not only in the service, because a stale process must not be able to
        # create a second live config.
        Index(
            "uq_config_single_published",
            "workspace_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    version_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=STATUS_DRAFT, index=True
    )
    name: Mapped[str | None] = mapped_column(String(200))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    parent_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agent_config_version.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )


class ConfigAuditLog(Base, WorkspaceMixin):
    """Append-only. Rows are never updated or deleted."""

    __tablename__ = "config_audit_log"
    __table_args__ = (
        CheckConstraint(
            "action IN ('create_draft','update_draft','publish','rollback')",
            name="ck_config_audit_action",
        ),
        Index("ix_config_audit_ws_created", "workspace_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    config_version_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agent_config_version.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
    diff_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now()
    )
