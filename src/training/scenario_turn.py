"""One turn of a scenario, and the database facts its assertions need.

Split out of `scenario_runner` so the runner file is about the LOOP and the
budget, and this one is about the two places a scenario has to read reality: the
orchestrator events that become a transcript row, and the order / handoff /
catalogue state that the transcript alone cannot show.
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.agent import orchestrator
from src.catalog.models import Product, ProductVariant
from src.channels.conversation_models import (
    STATUS_HANDOFF_HUMAN,
    STATUS_HANDOFF_PENDING,
    Conversation,
    Message,
)
from src.channels.handoff_models import HandoffEvent
from src.config.schemas import AgentConfig
from src.orders.models import Order, OrderItem
from src.training.assertions import ROLE_BOT, DbState, Turn

logger = logging.getLogger(__name__)


async def bot_turn(
    session: AsyncSession,
    bot_config: AgentConfig,
    conversation: Conversation,
    text: str,
    config_version_id: int | None,
) -> tuple[Turn, dict]:
    """One production turn, collapsed from its SSE events into a transcript row.

    Returns the row AND the terminal event's payload, because the runner has to
    know whether the bot actually answered. A guard that hands the conversation
    to a human, or one that stays silent, ends the bot's participation — and
    without that signal the runner kept paying the simulated customer to talk to
    a bot that was no longer listening.
    """
    reply_parts: list[str] = []
    message_id: int | None = None
    terminal: dict = {}
    async for event in orchestrator.handle_incoming_message(
        session, bot_config, conversation, text, config_version_id=config_version_id
    ):
        if event.event == orchestrator.EVENT_TOKEN:
            reply_parts.append(event.data.get("delta", ""))
        elif event.event in (orchestrator.EVENT_DONE, orchestrator.EVENT_ERROR):
            terminal = event.data
            message_id = event.data.get("message_id")

    tool_calls: list[dict] = []
    if message_id:
        # Read the stored calls rather than the `tool` events: the events carry
        # only a name, and `order_total_equals` needs the arguments.
        message = await session.get(Message, message_id)
        if message is not None:
            tool_calls = list(message.tool_calls_json or [])
    return Turn(role=ROLE_BOT, text="".join(reply_parts), tool_calls=tool_calls), terminal


async def handoff_trigger(session: AsyncSession, conversation_id) -> str:
    """Why this conversation was handed over, or an empty string.

    The runner needs this to tell a REAL failure from an exhausted allowance: a
    conversation handed off because the sandbox daily budget ran out says nothing
    about the prompt under test, and reporting it as `failed` puts a false
    regression on the publish screen.
    """
    return (
        await session.scalar(
            select(HandoffEvent.triggered_by)
            .where(HandoffEvent.conversation_id == conversation_id)
            .order_by(HandoffEvent.id.desc())
            .limit(1)
        )
    ) or ""


async def collect_db_state(
    session: AsyncSession, conversation: Conversation, workspace_id: int
) -> DbState:
    """The facts assertions need that the transcript cannot show.

    `catalog_prices` is every number the bot may legitimately say out loud:
    variant prices, order totals, AND per-line subtotals (`unit_price × quantity`).
    All three are arithmetic on real prices rather than new ones, and leaving the
    subtotals out made "hai đôi là 2.400.000đ" read as an invented price — a
    false alarm on exactly the behaviour the scenario wanted.
    """
    orders = (
        (
            await session.execute(
                select(Order).where(Order.conversation_id == conversation.id)
            )
        )
        .scalars()
        .all()
    )
    prices = set(
        (
            await session.execute(
                select(ProductVariant.price)
                .join(Product, Product.id == ProductVariant.product_id)
                .where(Product.workspace_id == workspace_id)
            )
        )
        .scalars()
        .all()
    )
    prices.update(order.total_amount for order in orders)

    if orders:
        line_totals = (
            await session.execute(
                select(OrderItem.unit_price, OrderItem.quantity).where(
                    OrderItem.order_id.in_([order.id for order in orders])
                )
            )
        ).all()
        prices.update(unit_price * quantity for unit_price, quantity in line_totals)

    return DbState(
        order_codes=[order.order_code for order in orders],
        order_totals={order.order_code: int(order.total_amount) for order in orders},
        handoff=conversation.status in (STATUS_HANDOFF_PENDING, STATUS_HANDOFF_HUMAN),
        catalog_prices=frozenset(int(price) for price in prices),
    )
