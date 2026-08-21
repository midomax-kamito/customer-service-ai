"""`GET /api/admin/dashboard/*` — what the bot spent and what it produced.

The frontend renders numbers; it computes none. Cost arrives already converted
to VND using `pricing.usd_to_vnd` snapshotted at call time (H12), so the SPA
holds no exchange rate and cannot drift from the ledger.

The date range is inclusive of both ends and interpreted as LOCAL calendar days
(M23). Defaults to the last 7 days including today, which is what an operator
opening the page wants to see.
"""

import logging
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Query

from src.admin_api import dashboard_queries as q
from src.admin_api.dashboard_schemas import (
    DashboardSummary,
    UsageBucket,
    UsageResponse,
)
from src.auth.dependencies import RequireEditor, SessionDep
from src.config.resolver import get_active_config
from src.core.errors import AppError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/dashboard", tags=["dashboard"])

DEFAULT_WORKSPACE_ID = 1
DEFAULT_RANGE_DAYS = 7
# A year of daily buckets is already more than a chart can show; beyond that the
# query stops being interactive.
MAX_RANGE_DAYS = 366


def _resolve_range(start: date | None, end: date | None, tz_name: str) -> tuple[date, date]:
    from src.core.time_utils import local_date

    today = local_date(tz_name=tz_name)
    finish = end or today
    begin = start or finish - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if begin > finish:
        raise AppError("invalid_range", "Ngày bắt đầu phải trước ngày kết thúc", 422)
    if (finish - begin).days + 1 > MAX_RANGE_DAYS:
        raise AppError("range_too_wide", f"Khoảng ngày tối đa {MAX_RANGE_DAYS} ngày", 422)
    return begin, finish


@router.get("/usage", response_model=UsageResponse)
async def read_usage(
    session: SessionDep,
    _: RequireEditor,
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    group_by: str = Query(q.GROUP_DAY),
) -> UsageResponse:
    if group_by not in q.GROUP_BY_CHOICES:
        raise AppError("invalid_group_by", "group_by chỉ nhận day|channel|purpose", 422)

    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    tz_name = config.general.timezone
    begin, finish = _resolve_range(from_date, to_date, tz_name)
    start, end = q.day_bounds(begin, finish, tz_name)

    rows = await q.fetch_rows(
        session,
        q.usage_totals_stmt(DEFAULT_WORKSPACE_ID, start, end, group_by, tz_name),
    )
    buckets = [
        UsageBucket(
            label=str(row.label),
            tokens_in=int(row.tokens_in),
            tokens_out=int(row.tokens_out),
            cost_vnd=Decimal(row.cost_vnd),
            calls=int(row.calls),
        )
        for row in rows
    ]
    return UsageResponse(
        group_by=group_by,
        from_date=begin,
        to_date=finish,
        timezone=tz_name,
        items=buckets,
        total_tokens_in=sum(b.tokens_in for b in buckets),
        total_tokens_out=sum(b.tokens_out for b in buckets),
        total_cost_vnd=sum((b.cost_vnd for b in buckets), Decimal(0)),
    )


@router.get("/summary", response_model=DashboardSummary)
async def read_summary(
    session: SessionDep,
    _: RequireEditor,
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
) -> DashboardSummary:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    tz_name = config.general.timezone
    begin, finish = _resolve_range(from_date, to_date, tz_name)
    start, end = q.day_bounds(begin, finish, tz_name)

    conversations = (
        await q.fetch_rows(
            session, q.conversation_summary_stmt(DEFAULT_WORKSPACE_ID, start, end)
        )
    )[0]
    orders = (
        await q.fetch_rows(session, q.order_summary_stmt(DEFAULT_WORKSPACE_ID, start, end))
    )[0]
    usage = await q.fetch_rows(
        session, q.usage_totals_stmt(DEFAULT_WORKSPACE_ID, start, end, q.GROUP_PURPOSE, tz_name)
    )

    total_conversations = int(conversations.conversations)
    handoffs = int(conversations.handoffs)
    return DashboardSummary(
        from_date=begin,
        to_date=finish,
        timezone=tz_name,
        conversations=total_conversations,
        handoffs=handoffs,
        # Computed here rather than in the browser: a rate is a business number
        # and both sides of the division must come from the same query.
        handoff_rate=round(handoffs / total_conversations, 4) if total_conversations else 0.0,
        orders=int(orders.orders),
        paid_orders=int(orders.paid_orders),
        revenue_vnd=int(orders.revenue_vnd),
        cost_vnd=sum((Decimal(row.cost_vnd) for row in usage), Decimal(0)),
    )
