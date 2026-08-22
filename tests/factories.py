"""Row builders for the Phase 03 tests.

Deliberately thin: each helper writes ONE real row through the ORM so tests
exercise the same constraints production does. Nothing here fakes the database.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from src.agent.llm.fake_provider import FAKE_MODEL_NAME, fake_price_entry
from src.catalog.models import Product, ProductVariant
from src.channels.conversation_models import Conversation
from src.channels.models import CHANNEL_PREVIEW, Channel
from src.config.defaults import build_default_config
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now

_next_haravan_id = iter(range(900_000_000, 999_999_999))


async def make_product(
    session: AsyncSession,
    *,
    title: str = "Giày Pickleball Kamito",
    variants: list[dict] | None = None,
) -> tuple[Product, list[ProductVariant]]:
    product = Product(
        workspace_id=1,
        haravan_id=next(_next_haravan_id),
        title=title,
        vendor="KAMITO",
        product_type="Pickleball",
        description_text="Giày thi đấu đế bám sân.",
        is_active=True,
        synced_at=utc_now(),
    )
    session.add(product)
    await session.flush()

    specs = variants or [{"title": "Đen / 42", "price": 1_200_000, "inventory_quantity": 5}]
    rows = []
    for spec in specs:
        variant = ProductVariant(
            product_id=product.id,
            haravan_variant_id=next(_next_haravan_id),
            sku=spec.get("sku", f"SKU-{next(_next_haravan_id)}"),
            title=spec.get("title", "Mặc định"),
            price=spec.get("price", 100_000),
            inventory_quantity=spec.get("inventory_quantity", 1),
            inventory_management="haravan",
            option1=spec.get("option1"),
            option2=spec.get("option2"),
            is_active=True,
        )
        session.add(variant)
        rows.append(variant)
    await session.flush()
    return product, rows


async def make_conversation(
    session: AsyncSession, channel: Channel, *, is_sandbox: bool = False
) -> Conversation:
    conversation = Conversation(
        id=uuid.uuid4(),
        workspace_id=1,
        channel_id=channel.id,
        channel_type=channel.type,
        status="active",
        is_sandbox=is_sandbox,
    )
    session.add(conversation)
    await session.flush()
    return conversation


async def make_sandbox_channel(session: AsyncSession) -> Channel:
    channel = Channel(workspace_id=1, type=CHANNEL_PREVIEW, name="Preview")
    session.add(channel)
    await session.flush()
    return channel


def build_config(**overrides) -> AgentConfig:
    """Default config, switched to the fake model and a working payment account.

    The fake model needs a price entry or `AgentConfig` refuses to validate (H12
    fail-fast), which is exactly the behaviour under test elsewhere.
    """
    payload = build_default_config().model_dump(mode="json")
    payload["llm"]["model"] = FAKE_MODEL_NAME
    payload["llm"]["summary_model"] = FAKE_MODEL_NAME
    payload["pricing"]["models"] = {FAKE_MODEL_NAME: fake_price_entry()}
    # The simulated customer in a scenario run goes through the same gateway
    # override, so it has to name the same (priced) fake model.
    payload["training"]["scenario_model"] = FAKE_MODEL_NAME
    payload["payment"]["account_number"] = "0123456789"
    payload["payment"]["bank_code"] = "MBBank"

    for dotted, value in overrides.items():
        section, _, field = dotted.partition(".")
        payload[section][field] = value
    return AgentConfig.model_validate(payload)
