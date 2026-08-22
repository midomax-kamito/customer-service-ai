"""The scenario runner: turn loop, spending ceilings, and what gets recorded.

Both sides of the conversation are the scripted `FunctionModel`, so the suite
makes zero network calls — the exact constraint that made end-to-end testing
impossible in the legacy project, designed around here.
"""

import uuid

import pytest
from sqlalchemy import select

from src.agent.llm import gateway
from src.agent.llm.fake_provider import ScriptedTurn, build_fake_model
from src.channels.conversation_models import Conversation
from src.channels.models import CHANNEL_SCENARIO
from src.training.assertions import ROLE_BOT, ROLE_CUSTOMER
from src.training.models import (
    RUN_ABORTED_BUDGET,
    RUN_FAILED,
    RUN_PASSED,
    Scenario,
    ScenarioRun,
)
from src.training.scenario_runner import create_pending_runs, run_scenario
from src.usage.models import PURPOSE_SCENARIO, LlmUsage
from tests.factories import build_config


@pytest.fixture(autouse=True)
def scripted_model():
    """One script answers as both the customer and the bot."""
    model, script = build_fake_model([ScriptedTurn(text="Dạ em nghe ạ.")])
    gateway.set_model_override(model)
    yield script
    gateway.set_model_override(None)


@pytest.fixture
def config():
    cfg = build_config()
    cfg.embedding.provider = "fake"
    cfg.embedding.model = "fake-embedding"
    # Unlimited unless a test says otherwise; zero means no ceiling.
    cfg.training.scenario_budget_tokens = 0
    cfg.training.scenario_budget_vnd = 0
    return cfg


async def make_scenario(session, *, max_turns: int = 2, assertions: list[dict] | None = None):
    scenario = Scenario(
        workspace_id=1,
        name=f"Kịch bản {uuid.uuid4().hex[:6]}",
        description="",
        persona_prompt="Bạn là khách hỏi mua giày.",
        goal="Hỏi giá.",
        max_turns=max_turns,
        assertions_json=assertions or [],
        is_active=True,
    )
    session.add(scenario)
    await session.flush()
    return scenario


async def play(session, config, scenario, **kwargs):
    run = (
        await create_pending_runs(
            session, [scenario], config_version_id=None, batch_id=uuid.uuid4()
        )
    )[0]
    return await run_scenario(session, config, config, scenario, run)


# --- the loop -----------------------------------------------------------------


async def test_a_run_plays_every_turn_and_records_the_transcript(session, seeded, config):
    scenario = await make_scenario(session, max_turns=3)

    run = await play(session, config, scenario)

    assert run.turns == 3
    roles = [row["role"] for row in run.transcript_json]
    assert roles == [ROLE_CUSTOMER, ROLE_BOT] * 3
    assert run.status == RUN_PASSED  # no assertions to fail
    assert run.finished_at is not None


async def test_max_turns_is_capped_by_the_config_ceiling(session, seeded, config):
    config.training.scenario_turn_limit = 2
    scenario = await make_scenario(session, max_turns=50)

    run = await play(session, config, scenario)

    assert run.turns == 2


async def test_the_conversation_is_sandboxed_on_the_scenario_channel(session, seeded, config):
    """C2: the isolation is the EXISTING flag, not a new mechanism."""
    scenario = await make_scenario(session)

    run = await play(session, config, scenario)

    conversation = await session.get(Conversation, run.conversation_id)
    assert conversation.channel_type == CHANNEL_SCENARIO
    assert conversation.is_sandbox is True


# --- assertions decide the verdict -------------------------------------------


async def test_a_failing_assertion_fails_the_run(session, seeded, config):
    scenario = await make_scenario(
        session, max_turns=1, assertions=[{"type": "tool_called", "name": "create_order"}]
    )

    run = await play(session, config, scenario)

    assert run.status == RUN_FAILED
    assert run.fail_count == 1
    assert run.assertion_results_json[0]["type"] == "tool_called"


async def test_a_passing_assertion_passes_the_run(session, seeded, config):
    scenario = await make_scenario(
        session, max_turns=1, assertions=[{"type": "order_created", "value": False}]
    )

    run = await play(session, config, scenario)

    assert run.status == RUN_PASSED
    assert run.pass_count == 1


# --- the ceilings -------------------------------------------------------------


async def test_a_tiny_token_budget_aborts_before_the_first_bot_turn(session, seeded, config):
    """The ceiling stops the run BEFORE the next expensive call, not after it."""
    config.training.scenario_budget_tokens = 1
    scenario = await make_scenario(session, max_turns=8)

    run = await play(session, config, scenario)

    assert run.status == RUN_ABORTED_BUDGET
    assert run.turns == 0
    assert "trần token" in run.error_message


async def test_a_tiny_vnd_budget_aborts_and_does_not_exceed_it(session, seeded, config):
    config.training.scenario_budget_vnd = 0.000001
    scenario = await make_scenario(session, max_turns=8)

    run = await play(session, config, scenario)

    assert run.status == RUN_ABORTED_BUDGET
    # One customer message was paid for; nothing after the ceiling was noticed.
    assert run.turns == 0


async def test_the_recorded_cost_is_the_ledger_total(session, seeded, config):
    """Two places holding the same money have to agree."""
    scenario = await make_scenario(session, max_turns=2)

    run = await play(session, config, scenario)

    rows = (
        (
            await session.execute(
                select(LlmUsage).where(LlmUsage.conversation_id == run.conversation_id)
            )
        )
        .scalars()
        .all()
    )
    assert rows, "a run that called a model must leave a ledger trail"
    assert float(run.cost_vnd) == pytest.approx(float(sum(row.cost_vnd for row in rows)))
    assert run.tokens_in == sum(row.tokens_in for row in rows)
    assert any(row.purpose == PURPOSE_SCENARIO for row in rows)


async def test_scenario_spend_does_not_move_a_channel_counter(session, seeded, config):
    """A test sweep must not eat the budget that keeps the bot answering."""
    from src.usage.models import ChannelDailyUsage

    scenario = await make_scenario(session, max_turns=1)
    run = await play(session, config, scenario)

    customer_rows = (
        (
            await session.execute(
                select(LlmUsage).where(
                    LlmUsage.conversation_id == run.conversation_id,
                    LlmUsage.purpose == PURPOSE_SCENARIO,
                )
            )
        )
        .scalars()
        .all()
    )
    assert all(row.channel_id is None for row in customer_rows)

    counters = (await session.execute(select(ChannelDailyUsage))).scalars().all()
    scenario_channel_ids = {
        conversation.channel_id
        for conversation in (await session.execute(select(Conversation))).scalars().all()
        if conversation.channel_type == CHANNEL_SCENARIO
    }
    # The bot half is billed to the scenario channel, which is sandbox and
    # excluded from the dashboard; the customer half is billed to no channel.
    assert all(row.channel_id in scenario_channel_ids for row in counters)


# --- H8: the row exists before the queue does ---------------------------------


async def test_pending_rows_are_written_before_any_work_happens(session, seeded, config):
    scenario = await make_scenario(session)
    batch_id = uuid.uuid4()

    runs = await create_pending_runs(
        session, [scenario], config_version_id=None, batch_id=batch_id
    )

    stored = (
        await session.execute(select(ScenarioRun).where(ScenarioRun.batch_id == batch_id))
    ).scalars().all()
    assert len(stored) == len(runs) == 1
    assert stored[0].status == "running"
    assert stored[0].conversation_id is None


# --- what the reviewer caught: false regressions and wasted turns -------------


async def test_a_budget_handoff_is_aborted_budget_not_failed(session, seeded, config):
    """The sandbox daily allowance running out says nothing about the prompt.

    Recording it as `failed` put a scenario in the publish screen's regression
    list for a reason that had nothing to do with the config under test — which
    is how a warning gets ignored.
    """
    # Zero the per-run ceiling out of the way, then exhaust the DAILY one so the
    # guard (not the runner) is what stops the conversation.
    config.budget.sandbox_daily_token_budget = 1
    config.budget.over_budget_action = "handoff"
    scenario = await make_scenario(
        session, max_turns=4, assertions=[{"type": "order_created", "value": True}]
    )

    run = await play(session, config, scenario)

    assert run.status == RUN_ABORTED_BUDGET
    assert "hạn mức" in run.error_message


async def test_the_run_stops_once_the_bot_has_been_handed_over(session, seeded, config):
    """After a handoff the bot is out; paying the customer model to keep talking
    to it buys nothing."""
    config.token_saving.handoff_keywords = ["dạ em nghe"]
    scenario = await make_scenario(session, max_turns=8)

    run = await play(session, config, scenario)

    # The scripted customer says "Dạ em nghe ạ." on turn one, which trips the
    # keyword guard; the loop must not run the remaining seven turns.
    assert run.turns == 1


async def test_the_run_stops_when_the_customer_says_it_is_done(session, seeded, config):
    from src.training.simulated_customer import END_MARKER

    model, _script = build_fake_model([ScriptedTurn(text=f"ok cảm ơn shop {END_MARKER}")])
    gateway.set_model_override(model)
    scenario = await make_scenario(session, max_turns=8)

    run = await play(session, config, scenario)

    assert run.turns == 1
    # The sentinel is stripped, so an assertion never sees it.
    assert END_MARKER not in run.transcript_json[0]["text"]
