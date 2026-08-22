"""Play one scenario end to end, under a hard spending ceiling.

The loop is: the cheap model says something as the customer, the REAL production
orchestrator answers it, repeat. Nothing about the bot side is special-cased —
same guards, same tools, same RAG, same config resolution — because a test that
runs a different code path proves nothing about the code that ships.

Three things this module refuses to do:

* **Keep spending after the ceiling.** Both ceilings
  (`training.scenario_budget_tokens` and `scenario_budget_vnd`) are checked after
  EVERY model call, and hitting one ends the run as `aborted_budget` — a result,
  not a failure: the scenario simply did not finish inside its allowance. It is a
  stop-before-the-next-call ceiling, not a hard cap: the call that crosses the
  line is already paid for by the time it is noticed.
* **Touch the real world.** The conversation is created on the `scenario`
  channel, which makes it `is_sandbox` — and Phase 03 already hangs the whole
  isolation story off that flag (no real stock held, `is_test` orders, no
  Haravan push, no outbound send). Nothing new is invented here; the tests in
  `tests/test_scenario_isolation.py` assert the existing mechanism holds.
* **Decide with an LLM.** Pass or fail comes from `assertions.py`, which is pure.

The budget settings come from the PUBLISHED config even when a draft is under
test, because a draft that raises its own spending limit should not be able to.
"""

import logging
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.conversation_models import Conversation
from src.channels.handoff_models import TRIGGER_BUDGET
from src.channels.models import CHANNEL_SCENARIO, Channel, Workspace
from src.config.schemas import AgentConfig
from src.core.time_utils import utc_now
from src.training import simulated_customer
from src.training.assertions import ROLE_CUSTOMER, Turn, run_assertions
from src.training.models import (
    RUN_ABORTED_BUDGET,
    RUN_FAILED,
    RUN_PASSED,
    RUN_RUNNING,
    Scenario,
    ScenarioRun,
)
from src.training.scenario_turn import bot_turn, collect_db_state, handoff_trigger
from src.usage.models import LlmUsage

logger = logging.getLogger(__name__)

SCENARIO_CHANNEL_NAME = "Kịch bản (nội bộ)"
DEFAULT_WORKSPACE_ID = 1


@dataclass(slots=True)
class RunTotals:
    tokens_in: int = 0
    tokens_out: int = 0
    cost_vnd: Decimal = field(default_factory=lambda: Decimal(0))

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out


async def get_or_create_scenario_channel(
    session: AsyncSession, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> Channel:
    """The synthetic channel every scenario conversation hangs off.

    Created on demand, like the preview channel: it exists because someone ran a
    scenario, and a fresh install should not carry a channel nobody has used.

    The workspace row is locked first, the same way `publish_service` serialises
    concurrent publishes. `channel`'s uniqueness is `(type, external_id)` and
    `external_id` is NULL here — Postgres treats NULLs as distinct, so the
    constraint does not fire and two runs starting at once on a fresh install
    would otherwise create two scenario channels, splitting the daily counter
    the sandbox budget is measured against.
    """
    await session.execute(
        select(Workspace.id).where(Workspace.id == workspace_id).with_for_update()
    )
    channel = await session.scalar(
        select(Channel).where(
            Channel.workspace_id == workspace_id, Channel.type == CHANNEL_SCENARIO
        )
    )
    if channel is None:
        channel = Channel(
            workspace_id=workspace_id, type=CHANNEL_SCENARIO, name=SCENARIO_CHANNEL_NAME
        )
        session.add(channel)
        await session.flush()
    return channel


def over_budget(config: AgentConfig, totals: RunTotals) -> str:
    """Which ceiling was hit, or an empty string. Zero means unlimited."""
    training = config.training
    if training.scenario_budget_tokens and totals.tokens >= training.scenario_budget_tokens:
        return f"chạm trần token ({totals.tokens}/{training.scenario_budget_tokens})"
    if (
        training.scenario_budget_vnd
        and totals.cost_vnd >= Decimal(str(training.scenario_budget_vnd))
    ):
        return f"chạm trần chi phí ({totals.cost_vnd:.0f}/{training.scenario_budget_vnd:.0f} VND)"
    return ""


async def create_pending_runs(
    session: AsyncSession,
    scenarios: list[Scenario],
    *,
    config_version_id: int | None,
    batch_id: uuid.UUID,
) -> list[ScenarioRun]:
    """Write one `running` row per scenario BEFORE the work is queued.

    H8: the task queue is at-most-once, so a worker that dies takes the task
    with it. These rows are the Postgres half of that contract — they give the
    UI something to poll immediately, and they are what
    `sweep_stale_scenario_runs` finds when the queue lost the job.
    """
    runs = [
        ScenarioRun(
            workspace_id=scenario.workspace_id,
            scenario_id=scenario.id,
            config_version_id=config_version_id,
            batch_id=batch_id,
            status=RUN_RUNNING,
            started_at=utc_now(),
        )
        for scenario in scenarios
    ]
    session.add_all(runs)
    await session.flush()
    return runs


async def run_scenario(
    session: AsyncSession,
    runner_config: AgentConfig,
    bot_config: AgentConfig,
    scenario: Scenario,
    run: ScenarioRun,
) -> ScenarioRun:
    """Play `scenario` against `bot_config` and fill in its `run` row.

    `runner_config` is the published config (budgets, simulated-customer model);
    `bot_config` is the version under test. They are the same object for a run
    against what is already live.
    """
    workspace_id = scenario.workspace_id
    config_version_id = run.config_version_id
    channel = await get_or_create_scenario_channel(session, workspace_id)
    conversation = Conversation(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        channel_id=channel.id,
        channel_type=channel.type,
        # C2. Not a parameter: a scenario conversation is sandbox by definition,
        # which is what stops it holding stock or reaching Haravan.
        is_sandbox=True,
        config_version_id=config_version_id,
        last_message_at=utc_now(),
    )
    session.add(conversation)
    run.conversation_id = conversation.id
    # Stamped again here, not just at enqueue: `started_at` is what the recovery
    # sweep measures, and a run that waited an hour in the queue has not been
    # running for an hour.
    run.started_at = utc_now()
    # Committed before the first model call so the row and its conversation are
    # durable, and so the next turn's counter upsert does not sit behind a lock
    # this transaction has been holding since the batch began.
    await session.commit()

    max_turns = min(scenario.max_turns, runner_config.training.scenario_turn_limit)
    transcript: list[Turn] = []
    totals = RunTotals()
    aborted = ""

    for _ in range(max_turns):
        customer_text, _usage = await simulated_customer.next_customer_message(
            session,
            runner_config,
            persona_prompt=scenario.persona_prompt,
            goal=scenario.goal,
            transcript=transcript,
            conversation_id=conversation.id,
            workspace_id=workspace_id,
        )
        # Checked here as well as after the bot turn: the customer half is a
        # model call too, and a run that is already over its ceiling must not pay
        # for an answer to it.
        await refresh_totals(session, conversation.id, totals)
        aborted = over_budget(runner_config, totals)
        if aborted or not customer_text:
            break

        finished, customer_text = simulated_customer.split_end_marker(customer_text)
        transcript.append(Turn(role=ROLE_CUSTOMER, text=customer_text))
        turn, terminal = await bot_turn(
            session, bot_config, conversation, customer_text, config_version_id
        )
        transcript.append(turn)
        # One commit per TURN, not one per run. Every bot turn upserts the shared
        # scenario channel's daily counter, and holding that row lock for the
        # whole run made `scenario_concurrency` a lie — the runs queued behind
        # each other on the first turn while occupying a connection each.
        await session.commit()

        await refresh_totals(session, conversation.id, totals)
        aborted = over_budget(runner_config, totals)
        if aborted:
            break

        # The bot has left the conversation: a guard handed it to a human or
        # chose to stay silent. Paying the customer model to keep talking to it
        # buys nothing, and the assertions already have everything they need.
        if terminal.get("handoff") or terminal.get("silent"):
            break
        if finished:
            break

    return await _finalise(
        session, run, scenario, conversation, transcript, totals, aborted, workspace_id
    )


async def refresh_totals(
    session: AsyncSession, conversation_id: uuid.UUID, totals: RunTotals
) -> RunTotals:
    """Re-read tokens and cost for this run from the ledger.

    Read back rather than accumulated in memory: the bot turn writes its own
    `llm_usage` row inside the orchestrator, and a second running total kept here
    would be a second source of truth for the same money.

    What this covers is every row the ledger ties to this CONVERSATION — the chat
    turns and the simulated customer. Query embeddings are not among them:
    `record_embedding_usage` has no conversation to attribute them to, so they
    are in the ledger under `purpose='embedding'` but outside this figure and
    outside the ceiling. At $0.20 per million tokens that is a rounding error
    against the chat spend, but it is not zero and the screen does not claim it.
    """
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(LlmUsage.tokens_in), 0),
                func.coalesce(func.sum(LlmUsage.tokens_out), 0),
                func.coalesce(func.sum(LlmUsage.cost_vnd), 0),
            ).where(LlmUsage.conversation_id == conversation_id)
        )
    ).one()
    totals.tokens_in, totals.tokens_out = int(row[0]), int(row[1])
    totals.cost_vnd = Decimal(row[2] or 0)
    return totals


async def _finalise(
    session: AsyncSession,
    run: ScenarioRun,
    scenario: Scenario,
    conversation: Conversation,
    transcript: list[Turn],
    totals: RunTotals,
    aborted: str,
    workspace_id: int,
) -> ScenarioRun:
    state = await collect_db_state(session, conversation, workspace_id)
    results = run_assertions(list(scenario.assertions_json or []), transcript, state)
    hard = [result for result in results if not result.soft]

    run.turns = len([turn for turn in transcript if turn.role == ROLE_CUSTOMER])
    run.tokens_in, run.tokens_out = totals.tokens_in, totals.tokens_out
    run.cost_vnd = totals.cost_vnd
    run.pass_count = sum(1 for result in hard if result.passed)
    run.fail_count = sum(1 for result in hard if not result.passed)
    run.transcript_json = [
        {"role": turn.role, "text": turn.text, "tool_calls": turn.tool_calls}
        for turn in transcript
    ]
    run.assertion_results_json = [result.to_json() for result in results]
    run.finished_at = utc_now()

    # A conversation the BUDGET GUARD took away from the bot is not evidence
    # about the prompt under test — the sandbox allowance ran out, which is the
    # same thing this run's own ceiling reports. Calling it `failed` put false
    # regressions on the publish screen, which is how a warning gets ignored.
    if not aborted and state.handoff:
        trigger = await handoff_trigger(session, conversation.id)
        if trigger == TRIGGER_BUDGET:
            aborted = "hết hạn mức token trong ngày của kênh sandbox"

    if aborted:
        run.status = RUN_ABORTED_BUDGET
        run.error_message = aborted
    else:
        run.status = RUN_PASSED if run.fail_count == 0 else RUN_FAILED

    logger.info(
        "scenario_run_finished",
        extra={
            "scenario_id": scenario.id,
            "run_id": run.id,
            "status": run.status,
            "turns": run.turns,
            "cost_vnd": float(run.cost_vnd),
        },
    )
    return run
