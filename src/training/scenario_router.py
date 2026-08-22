"""`/api/admin/training` — scenarios, runs, and the pre-publish comparison.

Starting a run spends real money on a real provider, so it is `admin` only and
the response states the ceiling it will run under. There is no public route into
any of this: a scenario run creates conversations and orders (test ones), and a
customer-facing endpoint that could trigger it would be a free way to burn the
shop budget.
"""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select

from src.auth.dependencies import RequireAdmin, RequireEditor, SessionDep
from src.config.resolver import get_active_config
from src.config.service import get_version
from src.core.errors import ConflictError, NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params, paginate
from src.training import scenario_service
from src.training.assertions import assertion_types
from src.training.models import Scenario, ScenarioRun
from src.training.run_presenter import to_run_detail, to_run_out
from src.training.scenario_runner import create_pending_runs
from src.training.schemas import (
    BOOL_PARAM,
    INT_PARAM,
    NAME_PARAM,
    TEXT_PARAM,
    AssertionSpec,
    AssertionTypeInfo,
    PublishCheck,
    RunAccepted,
    RunRequest,
    ScenarioOut,
    ScenarioPage,
    ScenarioRunDetail,
    ScenarioRunPage,
    ScenarioUpsert,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/training", tags=["training"])

PageDep = Annotated[PageParams, Depends(page_params)]
DEFAULT_WORKSPACE_ID = 1
SORTABLE = {"id", "name", "updated_at", "is_active"}
RUN_SORTABLE = {"id", "started_at", "status", "cost_vnd"}

# Which parameter the UI must ask for, per assertion type. Derived from the same
# frozensets the validator uses, so the dropdown cannot drift from the rules.


def _param_kind(name: str) -> str:
    if name in NAME_PARAM:
        return "name"
    if name in TEXT_PARAM:
        return "text"
    if name in INT_PARAM:
        return "int"
    if name in BOOL_PARAM:
        return "bool"
    return "none"


def to_scenario_out(row: Scenario) -> ScenarioOut:
    return ScenarioOut(
        id=row.id,
        name=row.name,
        description=row.description,
        persona_prompt=row.persona_prompt,
        goal=row.goal,
        max_turns=row.max_turns,
        assertions=[AssertionSpec.model_validate(spec) for spec in row.assertions_json or []],
        is_active=row.is_active,
        updated_at=row.updated_at,
    )


@router.get("/assertion-types", response_model=list[AssertionTypeInfo])
async def list_assertion_types(_: RequireEditor) -> list[AssertionTypeInfo]:
    """The registry itself, so the editor never carries a stale copy of it."""
    return [AssertionTypeInfo(type=name, param=_param_kind(name)) for name in assertion_types()]


@router.get("/scenarios", response_model=ScenarioPage)
async def list_scenarios(
    session: SessionDep, params: PageDep, _: RequireEditor, is_active: bool | None = None
) -> ScenarioPage:
    stmt = select(Scenario).where(Scenario.workspace_id == DEFAULT_WORKSPACE_ID)
    if params.q:
        stmt = stmt.where(Scenario.name.ilike(f"%{params.q}%"))
    if is_active is not None:
        stmt = stmt.where(Scenario.is_active.is_(is_active))
    stmt = apply_sort(stmt, Scenario, params.sort, allowed=SORTABLE, default="id")
    rows, total = await paginate(session, stmt, params)
    return ScenarioPage(
        items=[to_scenario_out(row) for row in rows],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.post("/scenarios", response_model=ScenarioOut, status_code=201)
async def create_scenario(
    body: ScenarioUpsert, session: SessionDep, actor: RequireEditor
) -> ScenarioOut:
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    existing = await session.scalar(
        select(Scenario).where(
            Scenario.workspace_id == DEFAULT_WORKSPACE_ID, Scenario.name == body.name.strip()
        )
    )
    if existing is not None:
        raise ConflictError("Đã có kịch bản trùng tên", code="scenario_name_taken")

    scenario = Scenario(workspace_id=DEFAULT_WORKSPACE_ID, assertions_json=[], max_turns=1)
    scenario_service.apply_upsert(scenario, body, config, created_by=actor.id)
    session.add(scenario)
    await session.commit()
    logger.info("scenario_created", extra={"scenario_id": scenario.id, "user_id": actor.id})
    return to_scenario_out(scenario)


@router.put("/scenarios/{scenario_id}", response_model=ScenarioOut)
async def update_scenario(
    scenario_id: int, body: ScenarioUpsert, session: SessionDep, _: RequireEditor
) -> ScenarioOut:
    scenario = await scenario_service.load_scenario(session, scenario_id)
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    scenario_service.apply_upsert(scenario, body, config)
    await session.commit()
    return to_scenario_out(scenario)


@router.delete("/scenarios/{scenario_id}", status_code=204)
async def delete_scenario(scenario_id: int, session: SessionDep, _: RequireEditor) -> None:
    scenario = await scenario_service.load_scenario(session, scenario_id)
    await session.delete(scenario)
    await session.commit()
    logger.info("scenario_deleted", extra={"scenario_id": scenario_id})


@router.post("/scenarios/seed", status_code=201)
async def seed_scenarios(session: SessionDep, actor: RequireAdmin) -> dict:
    """Load the starter suite. Idempotent — existing names are left untouched."""
    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    added = await scenario_service.seed_starter_scenarios(session, config, created_by=actor.id)
    await session.commit()
    return {"added": added}


@router.post("/runs", response_model=RunAccepted, status_code=status.HTTP_202_ACCEPTED)
async def start_runs(body: RunRequest, session: SessionDep, actor: RequireAdmin) -> RunAccepted:
    """Queue a batch. `admin` only — this one spends money on a real provider."""
    from src.worker.tasks.run_scenarios import run_scenarios

    config = await get_active_config(session, DEFAULT_WORKSPACE_ID)
    if body.config_version_id is not None:
        # Checked once, here. Left to the worker it fails once PER SCENARIO,
        # turning one typo into twenty error rows and no answer for the caller.
        await get_version(session, body.config_version_id)

    scenarios = await scenario_service.scenarios_to_run(session, body.scenario_ids)
    if not scenarios:
        raise NotFoundError("Không có kịch bản nào để chạy")

    batch_id = uuid.uuid4()
    # Rows first, queue second (H8): a task the queue loses still leaves a
    # `running` row for the sweep to close and for the screen to show.
    await create_pending_runs(
        session, scenarios, config_version_id=body.config_version_id, batch_id=batch_id
    )
    await session.commit()
    await run_scenarios.kiq(batch_id=str(batch_id))

    logger.info(
        "scenario_batch_queued",
        extra={"batch_id": str(batch_id), "count": len(scenarios), "user_id": actor.id},
    )
    return RunAccepted(
        batch_id=batch_id,
        scenario_count=len(scenarios),
        budget_tokens=config.training.scenario_budget_tokens,
        budget_vnd=config.training.scenario_budget_vnd,
    )


@router.get("/runs", response_model=ScenarioRunPage)
async def list_runs(
    session: SessionDep,
    params: PageDep,
    _: RequireEditor,
    scenario_id: int | None = None,
    batch_id: uuid.UUID | None = None,
    config_version_id: int | None = None,
) -> ScenarioRunPage:
    stmt = (
        select(ScenarioRun, Scenario.name)
        .join(Scenario, Scenario.id == ScenarioRun.scenario_id)
        .where(ScenarioRun.workspace_id == DEFAULT_WORKSPACE_ID)
    )
    if scenario_id is not None:
        stmt = stmt.where(ScenarioRun.scenario_id == scenario_id)
    if batch_id is not None:
        stmt = stmt.where(ScenarioRun.batch_id == batch_id)
    if config_version_id is not None:
        stmt = stmt.where(ScenarioRun.config_version_id == config_version_id)
    stmt = apply_sort(stmt, ScenarioRun, params.sort, allowed=RUN_SORTABLE, default="-started_at")

    total = (
        await session.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))
    ).scalar_one()
    rows = (await session.execute(stmt.limit(params.size).offset(params.offset))).all()
    return ScenarioRunPage(
        items=[to_run_out(run, name) for run, name in rows],
        total=int(total),
        page=params.page,
        size=params.size,
    )


@router.get("/runs/{run_id}", response_model=ScenarioRunDetail)
async def read_run(run_id: int, session: SessionDep, _: RequireEditor) -> ScenarioRunDetail:
    row = (
        await session.execute(
            select(ScenarioRun, Scenario.name)
            .join(Scenario, Scenario.id == ScenarioRun.scenario_id)
            .where(
                ScenarioRun.id == run_id, ScenarioRun.workspace_id == DEFAULT_WORKSPACE_ID
            )
        )
    ).first()
    if row is None:
        raise NotFoundError("Không tìm thấy lần chạy")
    return to_run_detail(row[0], row[1])


@router.get("/publish-check", response_model=PublishCheck)
async def publish_check(
    draft_version_id: int, session: SessionDep, _: RequireEditor
) -> PublishCheck:
    """Draft versus published, so nobody publishes a regression by accident."""
    return await scenario_service.build_publish_check(session, draft_version_id)
