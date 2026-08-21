"""Response models for the dashboard.

`cost_vnd` is `Decimal` all the way to JSON. Pydantic serialises it as a JSON
number, and the browser only ever formats it — the SPA never multiplies by an
exchange rate, because it does not have one (`pricing.usd_to_vnd` stays server
side).
"""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class DashboardModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UsageBucket(DashboardModel):
    # A local date (`2026-08-21`), a channel name, or a purpose — whichever the
    # caller grouped by. Always text so the chart needs no per-mode branch.
    label: str
    tokens_in: int
    tokens_out: int
    cost_vnd: Decimal
    calls: int


class UsageResponse(DashboardModel):
    group_by: str
    from_date: date
    to_date: date
    # Echoed back so the UI can label the axis honestly instead of guessing the
    # viewer's browser zone.
    timezone: str
    items: list[UsageBucket]
    total_tokens_in: int
    total_tokens_out: int
    total_cost_vnd: Decimal


class DashboardSummary(DashboardModel):
    from_date: date
    to_date: date
    timezone: str
    conversations: int
    handoffs: int
    handoff_rate: float
    orders: int
    paid_orders: int
    revenue_vnd: int
    cost_vnd: Decimal
