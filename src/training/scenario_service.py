"""Scenario CRUD, and the before/after comparison the publish screen shows.

The comparison is the point of the whole phase. "I changed the prompt and I think
it is better" is how the legacy bot regressed twice without anyone noticing; here
the draft is played against the same scenarios the published version was, and the
screen names every scenario that used to pass and now does not.

It is a WARNING, never a block. The person publishing knows things the scenarios
do not — but they have to see it and tick the box first.
"""

import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.models import STATUS_PUBLISHED, AgentConfigVersion
from src.config.schemas import AgentConfig
from src.core.errors import NotFoundError
from src.training.models import RUN_FAILED, RUN_PASSED, Scenario, ScenarioRun
from src.training.scenario_seed_data import SEED_SCENARIOS
from src.training.schemas import (
    AssertionSpec,
    PublishCheck,
    ScenarioComparison,
    ScenarioUpsert,
)

logger = logging.getLogger(__name__)

DEFAULT_WORKSPACE_ID = 1


async def load_scenario(
    session: AsyncSession, scenario_id: int, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> Scenario:
    scenario = await session.get(Scenario, scenario_id)
    if scenario is None or scenario.workspace_id != workspace_id:
        raise NotFoundError("Không tìm thấy kịch bản")
    return scenario


def apply_upsert(
    scenario: Scenario, body: ScenarioUpsert, config: AgentConfig, *, created_by: int | None = None
) -> Scenario:
    """Copy a validated request onto a row, clamping turns to the config ceiling.

    Clamped rather than rejected: `scenario_turn_limit` can be lowered after a
    scenario was written, and a scenario that suddenly 422s on save because of a
    config change someone else made is a bad way to learn about the limit.
    """
    scenario.name = body.name.strip()
    scenario.description = body.description
    scenario.persona_prompt = body.persona_prompt
    scenario.goal = body.goal
    scenario.max_turns = min(
        body.max_turns or config.training.scenario_default_max_turns,
        config.training.scenario_turn_limit,
    )
    scenario.assertions_json = [spec.to_json() for spec in body.assertions]
    scenario.is_active = body.is_active
    if created_by is not None:
        scenario.created_by = created_by
    return scenario


async def scenarios_to_run(
    session: AsyncSession, scenario_ids: list[int], workspace_id: int = DEFAULT_WORKSPACE_ID
) -> list[Scenario]:
    """The named scenarios, or every active one when nothing is named."""
    stmt = select(Scenario).where(Scenario.workspace_id == workspace_id)
    if scenario_ids:
        stmt = stmt.where(Scenario.id.in_(scenario_ids))
    else:
        stmt = stmt.where(Scenario.is_active.is_(True))
    return list((await session.execute(stmt.order_by(Scenario.id))).scalars().all())


async def seed_starter_scenarios(
    session: AsyncSession,
    config: AgentConfig,
    *,
    created_by: int | None = None,
    workspace_id: int = DEFAULT_WORKSPACE_ID,
) -> int:
    """Insert the starter scenarios that are missing. Returns how many were added.

    Matched BY NAME and never overwritten: a shop that has edited "Đòi giảm giá"
    to match its own wording must not have that edit reverted by someone pressing
    the seed button again.
    """
    existing = set(
        (
            await session.execute(
                select(Scenario.name).where(Scenario.workspace_id == workspace_id)
            )
        )
        .scalars()
        .all()
    )
    added = 0
    for spec in SEED_SCENARIOS:
        if spec["name"] in existing:
            continue
        session.add(
            Scenario(
                workspace_id=workspace_id,
                name=spec["name"],
                description=spec["description"],
                persona_prompt=spec["persona_prompt"],
                goal=spec["goal"],
                max_turns=min(
                    spec.get("max_turns") or config.training.scenario_default_max_turns,
                    config.training.scenario_turn_limit,
                ),
                assertions_json=[
                    AssertionSpec.model_validate(item).to_json() for item in spec["assertions"]
                ],
                is_active=True,
                created_by=created_by,
            )
        )
        added += 1

    await session.flush()
    logger.info("scenarios_seeded", extra={"added": added})
    return added


async def latest_runs(
    session: AsyncSession, config_version_id: int | None, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> dict[int, ScenarioRun]:
    """The most recent run of each scenario against one config version.

    Done as "max(started_at) per scenario" in SQL rather than by loading every
    run and picking in Python: a shop that runs the sweep before every publish
    accumulates thousands of rows within a month.
    """
    if config_version_id is None:
        return {}

    newest = (
        select(
            ScenarioRun.scenario_id,
            func.max(ScenarioRun.started_at).label("started_at"),
        )
        .where(
            ScenarioRun.workspace_id == workspace_id,
            ScenarioRun.config_version_id == config_version_id,
        )
        .group_by(ScenarioRun.scenario_id)
        .subquery()
    )
    rows = (
        (
            await session.execute(
                select(ScenarioRun).join(
                    newest,
                    (ScenarioRun.scenario_id == newest.c.scenario_id)
                    & (ScenarioRun.started_at == newest.c.started_at),
                )
            )
        )
        .scalars()
        .all()
    )
    return {row.scenario_id: row for row in rows}


async def build_publish_check(
    session: AsyncSession, draft_version_id: int, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> PublishCheck:
    """Draft versus published, scenario by scenario."""
    published = await session.scalar(
        select(AgentConfigVersion).where(
            AgentConfigVersion.workspace_id == workspace_id,
            AgentConfigVersion.status == STATUS_PUBLISHED,
        )
    )
    published_id = published.id if published else None

    draft_runs = await latest_runs(session, draft_version_id, workspace_id)
    published_runs = await latest_runs(session, published_id, workspace_id)

    scenarios = (
        (
            await session.execute(
                select(Scenario)
                .where(Scenario.workspace_id == workspace_id, Scenario.is_active.is_(True))
                .order_by(Scenario.id)
            )
        )
        .scalars()
        .all()
    )

    items: list[ScenarioComparison] = []
    for scenario in scenarios:
        draft = draft_runs.get(scenario.id)
        prior = published_runs.get(scenario.id)
        draft_status = draft.status if draft else None
        published_status = prior.status if prior else None
        items.append(
            ScenarioComparison(
                scenario_id=scenario.id,
                scenario_name=scenario.name,
                draft_status=draft_status,
                published_status=published_status,
                # Only a pass that became a fail counts. An aborted or errored
                # run is not evidence about the prompt, and calling it a
                # regression would train people to ignore the warning.
                regressed=published_status == RUN_PASSED and draft_status == RUN_FAILED,
                improved=published_status == RUN_FAILED and draft_status == RUN_PASSED,
            )
        )

    return PublishCheck(
        draft_version_id=draft_version_id,
        published_version_id=published_id,
        draft_pass=sum(1 for item in items if item.draft_status == RUN_PASSED),
        draft_fail=sum(1 for item in items if item.draft_status == RUN_FAILED),
        published_pass=sum(1 for item in items if item.published_status == RUN_PASSED),
        published_fail=sum(1 for item in items if item.published_status == RUN_FAILED),
        regressions=[item for item in items if item.regressed],
        items=items,
        draft_has_runs=bool(draft_runs),
    )
