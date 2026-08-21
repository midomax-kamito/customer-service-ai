"""The dashboard must agree with the ledger, and must exclude sandbox traffic.

The success criterion from the plan is "the VND total for a date range matches a
hand-written SQL sum with zero discrepancy". That is asserted literally here: the
same rows are summed twice, once by the endpoint and once by a raw query.
"""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select

from src.channels.models import CHANNEL_PREVIEW, Channel
from src.core.time_utils import local_date, utc_now
from src.orders.models import ORDER_PAID, Order
from src.usage.models import PURPOSE_CHAT, LlmUsage
from tests.conftest import login
from tests.factories import make_conversation


async def add_usage(session, *, channel_id, conversation_id, cost_vnd, tokens=100, days_ago=0):
    row = LlmUsage(
        workspace_id=1,
        channel_id=channel_id,
        conversation_id=conversation_id,
        provider="fake",
        model="fake-chat-model",
        purpose=PURPOSE_CHAT,
        tokens_in=tokens,
        tokens_out=tokens // 2,
        cost_vnd=Decimal(cost_vnd),
        cost_usd=Decimal("0.001"),
        created_at=utc_now() - timedelta(days=days_ago),
    )
    session.add(row)
    await session.flush()
    return row


async def test_usage_total_matches_a_hand_written_sum(client, seeded, session):
    await add_usage(session, channel_id=seeded["channel"].id, conversation_id=None, cost_vnd=120)
    await add_usage(session, channel_id=seeded["channel"].id, conversation_id=None, cost_vnd=80)
    await session.commit()

    await login(client)
    response = await client.get("/api/admin/dashboard/usage")
    assert response.status_code == 200, response.text

    expected = await session.scalar(select(func.sum(LlmUsage.cost_vnd)))
    assert Decimal(str(response.json()["total_cost_vnd"])) == expected


async def test_sandbox_traffic_is_excluded_at_the_query(client, seeded, session):
    """C2: preview spend must never inflate the cost-per-conversation figure."""
    real = await make_conversation(session, seeded["channel"])
    await add_usage(
        session, channel_id=seeded["channel"].id, conversation_id=real.id, cost_vnd=100
    )

    preview_channel = Channel(workspace_id=1, type=CHANNEL_PREVIEW, name="Preview")
    session.add(preview_channel)
    await session.flush()
    sandbox = await make_conversation(session, preview_channel, is_sandbox=True)
    await add_usage(
        session, channel_id=preview_channel.id, conversation_id=sandbox.id, cost_vnd=9_999
    )
    await session.commit()

    await login(client)
    usage = (await client.get("/api/admin/dashboard/usage")).json()

    assert Decimal(str(usage["total_cost_vnd"])) == Decimal(100)
    assert all("Preview" not in bucket["label"] for bucket in usage["items"])


async def test_grouping_by_day_uses_the_display_timezone(client, seeded, session):
    await add_usage(session, channel_id=seeded["channel"].id, conversation_id=None, cost_vnd=50)
    await session.commit()

    await login(client)
    usage = (await client.get("/api/admin/dashboard/usage?group_by=day")).json()

    assert usage["timezone"] == "Asia/Ho_Chi_Minh"
    assert usage["items"][-1]["label"] == local_date(tz_name=usage["timezone"]).isoformat()


async def test_grouping_choices_are_validated(client, seeded):
    await login(client)
    response = await client.get("/api/admin/dashboard/usage?group_by=; DROP TABLE llm_usage")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_group_by"


async def test_summary_excludes_test_orders(client, seeded, session):
    """C2 again, on the revenue side: a preview order is not a sale."""
    conversation = await make_conversation(session, seeded["channel"])
    session.add(
        Order(
            workspace_id=1,
            conversation_id=conversation.id,
            order_code="DH-REAL00001",
            idempotency_key="real-1",
            status=ORDER_PAID,
            total_amount=500_000,
            is_test=False,
        )
    )
    session.add(
        Order(
            workspace_id=1,
            conversation_id=conversation.id,
            order_code="DH-TEST00001",
            idempotency_key="test-1",
            status=ORDER_PAID,
            total_amount=9_000_000,
            is_test=True,
        )
    )
    await session.commit()

    await login(client)
    summary = (await client.get("/api/admin/dashboard/summary")).json()

    assert summary["orders"] == 1
    assert summary["revenue_vnd"] == 500_000


async def test_handoff_rate_is_computed_server_side(client, seeded, session):
    plain = await make_conversation(session, seeded["channel"])
    handed = await make_conversation(session, seeded["channel"])
    handed.status = "handoff_human"
    await session.commit()

    await login(client)
    summary = (await client.get("/api/admin/dashboard/summary")).json()

    assert summary["conversations"] == 2
    assert summary["handoffs"] == 1
    assert summary["handoff_rate"] == 0.5
    assert plain.id != handed.id


async def test_an_absurd_range_is_refused(client, seeded):
    await login(client)
    response = await client.get("/api/admin/dashboard/usage?from=1990-01-01&to=2030-01-01")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "range_too_wide"


async def test_reversed_range_is_refused(client, seeded):
    await login(client)
    response = await client.get("/api/admin/dashboard/usage?from=2026-08-20&to=2026-08-01")
    assert response.status_code == 422
