"""Play a batch of scenarios, and clean up after a worker that died mid-batch.

H8 in practice. The API writes one `running` `scenario_run` row per scenario and
then enqueues this task; the queue is at-most-once, so if the worker never picks
the job up (or dies half way) those rows would sit at `running` forever. The
`sweep_stale_scenario_runs` cron is the Postgres recovery path that closes them.

Concurrency is `training.scenario_concurrency` and each slot gets its OWN session:
one `AsyncSession` is not safe to share between concurrent tasks, and a scenario
that rolls back must not take its neighbours down with it.
"""

import asyncio
import logging
import uuid
from datetime import timedelta

from sqlalchemy import and_, or_, select

from src.config.resolver import get_active_config
from src.config.schemas import AgentConfig
from src.config.service import get_version
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.training.models import RUN_ERROR, RUN_RUNNING, Scenario, ScenarioRun
from src.training.scenario_runner import run_scenario
from src.worker.broker import broker

logger = logging.getLogger(__name__)


async def _load_bot_config(session, config_version_id: int | None) -> AgentConfig:
    """The config the BOT answers with: the version under test, or what is live."""
    if config_version_id is None:
        return await get_active_config(session)
    version = await get_version(session, config_version_id)
    return AgentConfig.model_validate(version.payload)


async def _run_one(run_id: int) -> str:
    """One scenario, in its own session and its own transaction."""
    async with SessionFactory() as session:
        try:
            run = await session.get(ScenarioRun, run_id)
            if run is None or run.status != RUN_RUNNING:
                return "skipped"
            scenario = await session.get(Scenario, run.scenario_id)
            if scenario is None:
                return "skipped"

            runner_config = await get_active_config(session, run.workspace_id)
            bot_config = await _load_bot_config(session, run.config_version_id)
            await run_scenario(session, runner_config, bot_config, scenario, run)
            await session.commit()
            return run.status
        except Exception as exc:  # noqa: BLE001
            # The transcript is gone with the rollback, but the VERDICT must
            # survive: a run that vanishes looks like one that was never started.
            await session.rollback()
            logger.exception("scenario_run_failed", extra={"run_id": run_id})
            await _mark_error(run_id, str(exc)[:500])
            return RUN_ERROR


async def _mark_error(run_id: int, message: str) -> None:
    async with SessionFactory() as session:
        run = await session.get(ScenarioRun, run_id)
        if run is not None and run.status == RUN_RUNNING:
            run.status = RUN_ERROR
            run.error_message = message
            run.finished_at = utc_now()
            await session.commit()


@broker.task(task_name="run_scenarios")
async def run_scenarios(batch_id: str) -> dict:
    """Execute every `running` row of one batch, `scenario_concurrency` at a time."""
    async with SessionFactory() as session:
        config = await get_active_config(session)
        run_ids = list(
            (
                await session.execute(
                    select(ScenarioRun.id)
                    .where(
                        ScenarioRun.batch_id == uuid.UUID(batch_id),
                        ScenarioRun.status == RUN_RUNNING,
                    )
                    .order_by(ScenarioRun.id)
                )
            )
            .scalars()
            .all()
        )

    limit = asyncio.Semaphore(config.training.scenario_concurrency)

    async def _guarded(run_id: int) -> str:
        async with limit:
            return await _run_one(run_id)

    # `return_exceptions=True`: `_run_one` already swallows its own failures, but
    # if `_mark_error` itself raises (a dead connection, say) a bare gather would
    # abandon every sibling coroutine mid-run.
    statuses = await asyncio.gather(
        *(_guarded(run_id) for run_id in run_ids), return_exceptions=True
    )
    statuses = [
        RUN_ERROR if isinstance(status, BaseException) else status for status in statuses
    ]
    logger.info(
        "scenario_batch_finished",
        extra={"batch_id": batch_id, "count": len(run_ids)},
    )
    return {"batch_id": batch_id, "total": len(run_ids), "statuses": statuses}


@broker.task(task_name="sweep_stale_scenario_runs", schedule=[{"cron": "*/30 * * * *"}])
async def sweep_stale_scenario_runs() -> dict:
    """Close runs whose worker never finished them (the H8 recovery path).

    TWO cutoffs, because `running` covers two different situations. A row with a
    `conversation_id` has actually started and is stuck; a row without one is
    still QUEUED behind a busy worker and has done nothing wrong. Measuring both
    against the same one-hour window cancelled queued work during any long batch
    and reported it as "worker không hoàn tất".
    """
    async with SessionFactory() as session:
        config = await get_active_config(session)
        started_cutoff = utc_now() - timedelta(hours=config.training.scenario_stale_run_hours)
        queued_cutoff = utc_now() - timedelta(hours=config.training.scenario_queued_run_hours)
        stale = list(
            (
                await session.execute(
                    select(ScenarioRun).where(
                        ScenarioRun.status == RUN_RUNNING,
                        or_(
                            and_(
                                ScenarioRun.conversation_id.is_not(None),
                                ScenarioRun.started_at < started_cutoff,
                            ),
                            and_(
                                ScenarioRun.conversation_id.is_(None),
                                ScenarioRun.started_at < queued_cutoff,
                            ),
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
        for run in stale:
            run.status = RUN_ERROR
            run.error_message = "Lần chạy bị bỏ dở (worker không hoàn tất)"
            run.finished_at = utc_now()
        await session.commit()

    if stale:
        logger.warning("scenario_runs_swept", extra={"count": len(stale)})
    return {"swept": len(stale)}
