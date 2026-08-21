"""Response models for the order and payment reconciliation screens."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from src.core.pagination import Page


class ReconModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrderSummary(ReconModel):
    id: int
    order_code: str
    status: str
    total_amount: int
    customer_name: str | None
    customer_phone: str | None
    haravan_push_status: str
    haravan_push_attempts: int
    haravan_order_id: str | None
    is_test: bool
    paid_at: datetime | None
    created_at: datetime
    # H9: set when the order has been awaiting payment longer than
    # `orders.pending_payment_alert_hours`. Computed server-side so every screen
    # agrees on what "overdue" means.
    is_overdue: bool = False


class OrderItemOut(ReconModel):
    variant_id: int | None
    sku: str | None
    title: str
    quantity: int
    unit_price: int
    line_total: int


class OrderDetail(OrderSummary):
    address: str | None
    note: str | None
    haravan_last_error: str | None
    conversation_id: str | None
    items: list[OrderItemOut]


class PaymentTransactionOut(ReconModel):
    id: int
    sepay_transaction_id: int
    gateway: str
    transaction_date: str
    transfer_amount: int
    content: str
    reference_code: str
    status: str
    source: str
    matched_order_code: str | None
    created_at: datetime
    # Contains the payer's own account number, so it is admin-only and is never
    # part of a list response. `None` for an editor even on the detail view.
    raw_payload: dict[str, Any] | None = None


OrderPage = Page[OrderSummary]
PaymentTransactionPage = Page[PaymentTransactionOut]
