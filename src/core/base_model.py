"""Declarative base and shared column mixins.

Every timestamp column is TIMESTAMPTZ. The old project stored naive local times
and drifted; that bug class is closed at the type level here.
"""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.core.time_utils import utc_now


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    """Created/updated stamps.

    Both a Python default and a server default are declared. The Python default
    is what the ORM uses, so an object carries its timestamp immediately after
    flush (no lazy refresh, which would need IO at serialisation time). The
    server default covers rows inserted by raw SQL or by a migration.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class WorkspaceMixin:
    """Tenant key. Kept on every business table so multi-workspace stays open,
    but no date/time logic is parameterised per tenant (M23)."""

    workspace_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default="1"
    )
