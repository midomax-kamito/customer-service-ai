"""The SQL behind the dashboard. Aggregation happens in Postgres, never in Python.

Two rules this module exists to enforce:

* **C2 — sandbox spend is excluded at the FIRST query, not filtered later.**
  Preview and scenario traffic runs the real pipeline and costs real tokens, so
  it lands in `llm_usage` like everything else. If the dashboard counted it, the
  "what does a customer conversation cost" number would be wrong from day one
  and Phase 06 would have to retrofit the filter. It is applied here instead.
* **M23 — one global display timezone.** Daily buckets are cut at midnight in
  `general.timezone`, resolved through `core.time_utils`, not per workspace.

Costs are returned as `Decimal` and rounded once at the edge. VND has no minor
unit, but the per-call figures are fractions of a đồng and summing floats over
thousands of rows drifts.
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy import Select, String, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import (
    STATUS_HANDOFF_HUMAN,
    STATUS_HANDOFF_PENDING,
    Conversation,
)
from src.channels.models import SANDBOX_CHANNEL_TYPES, Channel
from src.core.time_utils import display_tz
from src.orders.models import ORDER_PAID, Order
from src.usage.models import LlmUsage

GROUP_DAY = "day"
GROUP_CHANNEL = "channel"
GROUP_PURPOSE = "purpose"
GROUP_BY_CHOICES = (GROUP_DAY, GROUP_CHANNEL, GROUP_PURPOSE)

HANDOFF_STATUSES = (STATUS_HANDOFF_PENDING, STATUS_HANDOFF_HUMAN)


def local_day(column, tz_name: str):
    """Calendar day of a `timestamptz` in the display timezone.

    `AT TIME ZONE` on a timestamptz yields the wall-clock time in that zone, so
    truncating afterwards puts the boundary at local midnight — which is what an
    operator means by "yesterday".
    """
    return func.date(func.timezone(tz_name, column))


def _real_traffic_only(stmt: Select) -> Select:
    """C2: drop preview/scenario rows.

    A usage row is sandbox when its conversation says so OR when it was billed
    to a synthetic channel. Both are checked because embedding calls carry a
    channel but no conversation, and a guard-stopped turn can carry a
    conversation but no channel.
    """
    return (
        stmt.outerjoin(Conversation, Conversation.id == LlmUsage.conversation_id)
        .outerjoin(Channel, Channel.id == LlmUsage.channel_id)
        .where(
            or_(Conversation.id.is_(None), Conversation.is_sandbox.is_(False)),
            or_(Channel.id.is_(None), Channel.type.notin_(tuple(SANDBOX_CHANNEL_TYPES))),
        )
    )


def usage_totals_stmt(
    workspace_id: int, start: datetime, end: datetime, group_by: str, tz_name: str
) -> Select:
    """One row per bucket: label, tokens in/out, cost."""
    if group_by == GROUP_CHANNEL:
        label = func.coalesce(Channel.name, "(hệ thống)")
    elif group_by == GROUP_PURPOSE:
        label = LlmUsage.purpose
    else:
        # Cast to text so every grouping returns the same column type and the
        # response model needs no per-mode branch.
        label = func.cast(local_day(LlmUsage.created_at, tz_name), String)

    stmt = select(
        label.label("label"),
        func.coalesce(func.sum(LlmUsage.tokens_in), 0).label("tokens_in"),
        func.coalesce(func.sum(LlmUsage.tokens_out), 0).label("tokens_out"),
        func.coalesce(func.sum(LlmUsage.cost_vnd), 0).label("cost_vnd"),
        func.count().label("calls"),
    ).select_from(LlmUsage)

    stmt = _real_traffic_only(stmt).where(
        LlmUsage.workspace_id == workspace_id,
        LlmUsage.created_at >= start,
        LlmUsage.created_at < end,
    )
    return stmt.group_by(label).order_by(label)


def conversation_summary_stmt(
    workspace_id: int, start: datetime, end: datetime
) -> Select:
    """Conversation counts and how many reached a human."""
    return select(
        func.count().label("conversations"),
        func.coalesce(
            func.sum(case((Conversation.status.in_(HANDOFF_STATUSES), 1), else_=0)), 0
        ).label("handoffs"),
    ).where(
        Conversation.workspace_id == workspace_id,
        Conversation.is_sandbox.is_(False),
        Conversation.created_at >= start,
        Conversation.created_at < end,
    )


def order_summary_stmt(workspace_id: int, start: datetime, end: datetime) -> Select:
    """Order counts and paid revenue. `is_test` orders are never counted (C2)."""
    return select(
        func.count().label("orders"),
        func.coalesce(func.sum(case((Order.status == ORDER_PAID, 1), else_=0)), 0).label(
            "paid_orders"
        ),
        func.coalesce(
            func.sum(case((Order.status == ORDER_PAID, Order.total_amount), else_=0)), 0
        ).label("revenue_vnd"),
    ).where(
        Order.workspace_id == workspace_id,
        Order.is_test.is_(False),
        Order.created_at >= start,
        Order.created_at < end,
    )


async def fetch_rows(session: AsyncSession, stmt: Select) -> list:
    return list((await session.execute(stmt)).all())


def day_bounds(start: date, end: date, tz_name: str) -> tuple[datetime, datetime]:
    """Half-open UTC window covering [start, end] as LOCAL calendar days.

    Returned as naive local wall-clock times converted by the caller's query via
    the same timezone the bucketing uses, so an operator asking for "today" gets
    today in Saigon rather than in UTC.
    """
    zone = display_tz(tz_name)
    begin = datetime.combine(start, time.min, tzinfo=zone)
    finish = datetime.combine(end + timedelta(days=1), time.min, tzinfo=zone)
    return begin, finish
