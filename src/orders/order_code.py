"""Generate and read back the public order code.

Two halves of one contract:

* `generate_order_code` mints `DH-7K3M9QX2ZP` — random, not sequential. The
  legacy `DH12` let anyone enumerate other people's orders by counting.
* `parse_order_code` finds that code inside a bank transfer description, which is
  the only thread tying money arriving to an order.

Both read the prefix and length from config, so a shop that wants `HD` codes of
8 characters changes a setting rather than this file.
"""

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.schemas import AgentConfig
from src.core.id_generator import ALPHABET, new_order_code
from src.orders.models import Order

# Enough attempts that a collision is a lost cause rather than a flake: at the
# default 10 characters the space is 32^10, so five misses means something is
# structurally wrong (a truncated length, a broken RNG) and must surface.
MAX_GENERATION_ATTEMPTS = 5


class OrderCodeError(RuntimeError):
    pass


async def generate_order_code(session: AsyncSession, config: AgentConfig) -> str:
    """A code that is not already taken.

    The uniqueness index on `order.order_code` is the real guarantee; this loop
    only avoids making the insert fail in the common case.
    """
    prefix = config.orders.order_code_prefix
    length = config.orders.order_code_length

    for _ in range(MAX_GENERATION_ATTEMPTS):
        code = new_order_code(prefix, length)
        exists = await session.scalar(select(Order.id).where(Order.order_code == code).limit(1))
        if exists is None:
            return code

    raise OrderCodeError(
        f"Không sinh được mã đơn duy nhất sau {MAX_GENERATION_ATTEMPTS} lần thử — "
        "kiểm tra orders.order_code_length"
    )


def build_code_pattern(config: AgentConfig) -> re.Pattern[str]:
    """Regex matching this shop's codes anywhere inside a longer string.

    Three things banks do to a transfer description, all of which this has to
    survive because a code that fails to parse is money nobody can attribute:

    * They glue their own text around it, so the pattern is not anchored.
    * They change the case, so matching is case-insensitive.
    * **They strip punctuation.** `DH-7K3M9QX2ZP` arrives as `DH7K3M9QX2ZP` at
      several Vietnamese banks. So every non-alphanumeric character in the
      configured prefix is matched as optional, and the letters of the prefix
      tolerate arbitrary separators between them.
    """
    parts: list[str] = []
    for char in config.orders.order_code_prefix:
        if char.isalnum():
            parts.append(re.escape(char))
        else:
            parts.append(f"{re.escape(char)}?")
    length = config.orders.order_code_length
    return re.compile("".join(parts) + rf"([{ALPHABET}]{{{length}}})", re.IGNORECASE)


def parse_order_code(text: str | None, config: AgentConfig) -> str | None:
    """Pull the first order code out of a transfer description, canonicalised.

    Returns the code in the exact form stored in `order.order_code` — the
    configured prefix plus the upper-cased random part — regardless of how the
    bank mangled it on the way in.

    Returns None rather than raising: a transfer with no recognisable code is a
    normal event that must still be recorded as `unmatched`, not an error.
    """
    if not text:
        return None
    match = build_code_pattern(config).search(text)
    if match is None:
        return None
    return f"{config.orders.order_code_prefix}{match.group(1).upper()}"


def build_transfer_content(order_code: str, config: AgentConfig) -> str:
    """What the customer should type as the transfer description."""
    template = config.payment.transfer_content_template or "{order_code}"
    return template.format(order_code=order_code)
