"""Assemble the toolset for one turn, according to published config.

Which tools exist is a config decision, not a code decision: a shop that does not
want the bot holding stock sets `orders.reservation_ttl_minutes` handling off,
and a shop with no payment account configured must not have the bot promising a
QR it cannot produce.

Withholding the tool is stronger than telling the model not to use it. A tool
that is not in the schema cannot be called, whatever the customer says.
"""

import logging

from pydantic_ai import Tool

from src.agent.tools.check_stock import check_stock
from src.agent.tools.create_order import create_order
from src.agent.tools.deps import ToolDeps
from src.agent.tools.get_payment_qr import get_payment_qr
from src.agent.tools.handoff_to_human import handoff_to_human
from src.agent.tools.reserve_stock import reserve_stock
from src.agent.tools.search_products import search_products
from src.config.schemas import AgentConfig

logger = logging.getLogger(__name__)


def build_tools(config: AgentConfig) -> list[Tool[ToolDeps]]:
    """Every tool this configuration allows, in a stable order.

    Stable order matters for prompt caching (H12): the tool schemas are part of
    the static prefix, and reordering them between turns would invalidate the
    cache for no reason.
    """
    tools: list[Tool[ToolDeps]] = [
        Tool(search_products, takes_ctx=True),
        Tool(check_stock, takes_ctx=True),
    ]

    if config.orders.reservation_ttl_minutes > 0:
        tools.append(Tool(reserve_stock, takes_ctx=True))

    tools.append(Tool(create_order, takes_ctx=True))

    # No account number, no QR tool. Otherwise the bot creates an order and then
    # cannot tell the customer how to pay for it.
    if config.payment.account_number and config.payment.bank_code:
        tools.append(Tool(get_payment_qr, takes_ctx=True))

    if config.handoff.enabled:
        tools.append(Tool(handoff_to_human, takes_ctx=True))

    return tools


def tool_names(config: AgentConfig) -> list[str]:
    return [tool.name for tool in build_tools(config)]
