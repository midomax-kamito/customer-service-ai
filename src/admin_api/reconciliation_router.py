"""`/api/admin/orders` and `/api/admin/payments` — the reconciliation screens.

H9 is what shapes this module. A bank transfer can go missing in three ways —
SePay exhausts its retries, the customer types the wrong content, or they pay
after the order expired — and before this there was no way to see any of them,
let alone fix one. So the endpoints here are built around the recovery path:

* orders stuck in `pending_payment` past `orders.pending_payment_alert_hours`
  are flagged `is_overdue`, computed here so every screen agrees;
* callbacks that matched no order (`unmatched`) or matched the wrong amount
  (`partial`) are listable on their own;
* a failed Haravan push can be retried by hand.

Recording a payment by hand already exists (`POST /api/admin/payments/manual-record`,
Phase 03) and stays there — this module does not duplicate it.

`raw_payload` carries the PAYER's account number. It is admin-only and never
appears in a list response.
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from src.admin_api.reconciliation_presenter import (
    order_codes,
    overdue_before,
    to_order_summary,
    to_transaction,
)
from src.admin_api.reconciliation_schemas import (
    OrderDetail,
    OrderItemOut,
    OrderPage,
    PaymentTransactionOut,
    PaymentTransactionPage,
)
from src.auth.dependencies import CurrentUser, RequireEditor, SessionDep
from src.auth.models import ROLE_ADMIN
from src.catalog.schemas import TaskAccepted
from src.config.resolver import get_active_config
from src.core.errors import AppError, NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params, paginate
from src.orders.models import ORDER_PENDING_PAYMENT, Order, OrderItem
from src.payments.models import PaymentTransaction

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["reconciliation"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1
ORDER_SORTABLE = {"id", "created_at", "total_amount", "status", "paid_at"}
TX_SORTABLE = {"id", "created_at", "transfer_amount", "status"}

# Push states worth retrying. `pushed` is done and `skipped` was a deliberate
# choice (sandbox, or `orders.push_to_haravan` off), so neither is a failure.
RETRYABLE_PUSH_STATES = ("failed", "pending")



@router.get("/orders", response_model=OrderPage)
async def list_orders(
    session: SessionDep,
    params: PageDep,
    _: RequireEditor,
    status_filter: str | None = None,
    push_status: str | None = None,
    include_test: bool = False,
    overdue_only: bool = False,
) -> OrderPage:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    cutoff = overdue_before(config.orders.pending_payment_alert_hours)

    stmt = select(Order).where(Order.workspace_id == DEFAULT_WORKSPACE_ID)
    if not include_test:
        # C2: sandbox orders are hidden unless asked for, like everywhere else.
        stmt = stmt.where(Order.is_test.is_(False))
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    if push_status:
        stmt = stmt.where(Order.haravan_push_status == push_status)
    if overdue_only:
        stmt = stmt.where(Order.status == ORDER_PENDING_PAYMENT, Order.created_at < cutoff)
    if params.q:
        term = f"%{params.q}%"
        stmt = stmt.where(
            Order.order_code.ilike(term)
            | Order.customer_phone.ilike(term)
            | Order.customer_name.ilike(term)
        )

    stmt = apply_sort(stmt, Order, params.sort, allowed=ORDER_SORTABLE, default="-created_at")
    rows, total = await paginate(session, stmt, params)
    return OrderPage(
        items=[to_order_summary(order, cutoff) for order in rows],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.get("/orders/{order_code}", response_model=OrderDetail)
async def read_order(order_code: str, session: SessionDep, _: RequireEditor) -> OrderDetail:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    order = await session.scalar(
        select(Order).where(
            Order.order_code == order_code.strip().upper(),
            Order.workspace_id == DEFAULT_WORKSPACE_ID,
        )
    )
    if order is None:
        raise NotFoundError("Không tìm thấy đơn hàng")

    items = (
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id)))
        .scalars()
        .all()
    )
    summary = to_order_summary(order, overdue_before(config.orders.pending_payment_alert_hours))
    return OrderDetail(
        **summary.model_dump(),
        address=order.address,
        note=order.note,
        haravan_last_error=order.haravan_last_error,
        conversation_id=str(order.conversation_id) if order.conversation_id else None,
        items=[
            OrderItemOut(
                variant_id=item.variant_id,
                sku=item.sku or None,
                # The titles frozen at purchase time, not today's catalogue.
                title=f"{item.product_title} — {item.variant_title}".strip(" —"),
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=item.quantity * item.unit_price,
            )
            for item in items
        ],
    )


@router.post(
    "/orders/{order_code}/push", response_model=TaskAccepted, status_code=status.HTTP_202_ACCEPTED
)
async def retry_haravan_push(order_code: str, session: SessionDep, actor: RequireEditor):
    """Queue another attempt at handing this order to Haravan.

    Refuses anything already pushed or deliberately skipped: re-pushing a live
    order would duplicate it in the shop's system, which is worse than the
    failure being retried.
    """
    order = await session.scalar(
        select(Order).where(Order.order_code == order_code.strip().upper())
    )
    if order is None:
        raise NotFoundError("Không tìm thấy đơn hàng")
    if order.haravan_push_status not in RETRYABLE_PUSH_STATES:
        raise AppError(
            "push_not_retryable",
            f"Đơn đang ở trạng thái đẩy '{order.haravan_push_status}', không đẩy lại được",
            422,
        )

    from src.worker.tasks.push_order_to_haravan import push_order_to_haravan

    task = await push_order_to_haravan.kiq(order.order_code)
    logger.info(
        "haravan_push_retry_requested",
        extra={"order_code": order.order_code, "user_id": actor.id},
    )
    return TaskAccepted(
        task_id=task.task_id, message=f"Đã xếp hàng đẩy lại đơn {order.order_code}."
    )


@router.get("/payments/transactions", response_model=PaymentTransactionPage)
async def list_transactions(
    session: SessionDep, params: PageDep, _: RequireEditor, status_filter: str | None = None
) -> PaymentTransactionPage:
    """Bank callbacks, newest first. Filter to `unmatched`/`partial` to reconcile."""
    stmt = select(PaymentTransaction).where(
        PaymentTransaction.workspace_id == DEFAULT_WORKSPACE_ID
    )
    if status_filter:
        stmt = stmt.where(PaymentTransaction.status == status_filter)
    if params.q:
        term = f"%{params.q}%"
        stmt = stmt.where(
            PaymentTransaction.content.ilike(term) | PaymentTransaction.reference_code.ilike(term)
        )

    stmt = apply_sort(
        stmt, PaymentTransaction, params.sort, allowed=TX_SORTABLE, default="-created_at"
    )
    rows, total = await paginate(session, stmt, params)

    codes = await order_codes(session, [row.matched_order_id for row in rows])
    return PaymentTransactionPage(
        items=[to_transaction(row, codes.get(row.matched_order_id)) for row in rows],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.get("/payments/transactions/{transaction_id}", response_model=PaymentTransactionOut)
async def read_transaction(
    transaction_id: int, session: SessionDep, user: CurrentUser
) -> PaymentTransactionOut:
    """One callback. `raw_payload` is included for `admin` only.

    It holds the PAYER's own bank account number — a third party's data, which an
    editor has no reason to see while matching a transfer to an order.
    """
    transaction = await session.get(PaymentTransaction, transaction_id)
    if transaction is None or transaction.workspace_id != DEFAULT_WORKSPACE_ID:
        raise NotFoundError("Không tìm thấy giao dịch")

    codes = await order_codes(session, [transaction.matched_order_id])
    out = to_transaction(transaction, codes.get(transaction.matched_order_id))
    if user.role == ROLE_ADMIN:
        out.raw_payload = transaction.raw_payload
    return out


