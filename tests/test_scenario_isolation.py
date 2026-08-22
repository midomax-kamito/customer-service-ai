"""C2 from the scenario side: a test run must not touch the real world.

Phase 06 invents NO isolation of its own. It creates its conversation on the
`scenario` channel, which makes it `is_sandbox`, and Phase 03 already hangs
everything off that flag. These tests are the assertions that the chain still
holds end to end — they are what would break if someone "simplified" the sandbox
plumbing later.
"""

import uuid

import pytest
from sqlalchemy import select

from src.agent.llm import gateway
from src.agent.llm.fake_provider import ScriptedTurn, build_fake_model
from src.channels.conversation_models import Conversation
from src.channels.models import CHANNEL_SCENARIO
from src.orders.models import Order
from src.orders.service import CartLine, OrderDraft, create_order
from src.training.models import Scenario
from src.training.scenario_runner import (
    create_pending_runs,
    get_or_create_scenario_channel,
    run_scenario,
)
from tests.factories import build_config, make_product


@pytest.fixture(autouse=True)
def scripted_model():
    model, _script = build_fake_model([ScriptedTurn(text="Dạ em nghe ạ.")])
    gateway.set_model_override(model)
    yield
    gateway.set_model_override(None)


@pytest.fixture
def config():
    cfg = build_config()
    cfg.embedding.provider = "fake"
    cfg.embedding.model = "fake-embedding"
    cfg.training.scenario_budget_tokens = 0
    cfg.training.scenario_budget_vnd = 0
    # The push would be enabled on a real shop; the point is that `is_test` wins
    # over the config flag rather than depending on it being off.
    cfg.orders.push_to_haravan = True
    return cfg


async def scenario_conversation(session, config) -> Conversation:
    scenario = Scenario(
        workspace_id=1,
        name=f"Cách ly {uuid.uuid4().hex[:6]}",
        persona_prompt="Bạn hỏi giá.",
        max_turns=1,
        assertions_json=[],
        is_active=True,
    )
    session.add(scenario)
    await session.flush()

    run = (
        await create_pending_runs(session, [scenario], config_version_id=None, batch_id=uuid.uuid4())
    )[0]
    await run_scenario(session, config, config, scenario, run)
    return await session.get(Conversation, run.conversation_id)


async def test_the_scenario_channel_is_created_once(session, seeded, config):
    first = await get_or_create_scenario_channel(session)
    second = await get_or_create_scenario_channel(session)

    assert first.id == second.id
    assert first.type == CHANNEL_SCENARIO


async def test_an_order_from_a_scenario_is_marked_test_and_never_pushed(
    session, seeded, config
):
    conversation = await scenario_conversation(session, config)
    _product, variants = await make_product(session)

    result = await create_order(
        session,
        config,
        OrderDraft(
            conversation_id=conversation.id,
            items=[CartLine(variant_id=variants[0].id, quantity=1)],
            customer_name="Trần Văn A",
            customer_phone="0909123456",
            # Read from the conversation by the tool layer in production; passed
            # explicitly here because this test calls the service directly.
            is_sandbox=conversation.is_sandbox,
        ),
    )

    assert result.order.is_test is True
    # `push_to_haravan` is ON in this config, and it still must not be queued.
    assert result.order.haravan_push_status == "skipped"


async def test_the_haravan_task_refuses_a_test_order_whatever_the_config_says(
    session, seeded, config
):
    from src.worker.tasks.push_order_to_haravan import push_order_to_haravan

    conversation = await scenario_conversation(session, config)
    _product, variants = await make_product(session)
    result = await create_order(
        session,
        config,
        OrderDraft(
            conversation_id=conversation.id,
            items=[CartLine(variant_id=variants[0].id, quantity=1)],
            customer_name="Trần Văn A",
            customer_phone="0909123456",
            is_sandbox=True,
        ),
    )
    await session.commit()

    outcome = await push_order_to_haravan(result.order.order_code)
    assert outcome == {"skipped": "sandbox"}


async def test_scenario_orders_stay_out_of_the_revenue_query(session, seeded, config):
    """The dashboard filters on `is_test`; this proves the flag is actually set."""
    conversation = await scenario_conversation(session, config)
    _product, variants = await make_product(session)
    await create_order(
        session,
        config,
        OrderDraft(
            conversation_id=conversation.id,
            items=[CartLine(variant_id=variants[0].id, quantity=1)],
            customer_name="Trần Văn A",
            customer_phone="0909123456",
            is_sandbox=True,
        ),
    )
    await session.flush()

    countable = (
        (await session.execute(select(Order).where(Order.is_test.is_(False)))).scalars().all()
    )
    assert countable == []
