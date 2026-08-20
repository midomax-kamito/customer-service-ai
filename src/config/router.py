"""Admin API for the config engine.

Reads need `editor`; publish and rollback additionally pass through the C4 gate
inside the service, which can still reject an editor on protected paths.
"""

from typing import Annotated

from fastapi import APIRouter, Depends

from src.auth.dependencies import RequireEditor, SessionDep
from src.config import publish_service, service
from src.config.api_schemas import (
    ConfigVersionDetail,
    ConfigVersionPage,
    ConfigVersionSummary,
    CreateDraftRequest,
    DiffResponse,
    UpdateDraftRequest,
)
from src.config.diff import diff_payloads, protected_paths_in
from src.config.resolver import get_active_config
from src.config.schemas import AgentConfig
from src.core.pagination import PageParams, page_params

router = APIRouter(prefix="/api/admin/config", tags=["config"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1


@router.get("/active", response_model=AgentConfig)
async def read_active_config(session: SessionDep, _: RequireEditor) -> AgentConfig:
    """What the agent is running right now — resolved through the cache."""
    return await get_active_config(session, DEFAULT_WORKSPACE_ID)


@router.get("/versions", response_model=ConfigVersionPage)
async def list_versions(
    session: SessionDep, params: PageDep, _: RequireEditor
) -> ConfigVersionPage:
    rows, total = await service.list_versions(session, DEFAULT_WORKSPACE_ID, params)
    return ConfigVersionPage(
        items=[ConfigVersionSummary.model_validate(r) for r in rows],
        total=total,
        page=params.page,
        size=params.size,
    )


@router.get("/versions/{version_id}", response_model=ConfigVersionDetail)
async def read_version(
    version_id: int, session: SessionDep, _: RequireEditor
) -> ConfigVersionDetail:
    version = await service.get_version(session, version_id)
    return ConfigVersionDetail.model_validate(version)


@router.post("/versions", response_model=ConfigVersionDetail, status_code=201)
async def create_draft(
    body: CreateDraftRequest, session: SessionDep, actor: RequireEditor
) -> ConfigVersionDetail:
    draft = await service.create_draft(
        session,
        workspace_id=DEFAULT_WORKSPACE_ID,
        actor=actor,
        name=body.name,
        note=body.note,
        from_version_id=body.from_version_id,
    )
    return ConfigVersionDetail.model_validate(draft)


@router.put("/versions/{version_id}", response_model=ConfigVersionDetail)
async def update_draft(
    version_id: int, body: UpdateDraftRequest, session: SessionDep, actor: RequireEditor
) -> ConfigVersionDetail:
    version = await service.update_draft(
        session,
        version_id=version_id,
        payload=body.payload,
        actor=actor,
        name=body.name,
        note=body.note,
    )
    return ConfigVersionDetail.model_validate(version)


@router.post("/versions/{version_id}/publish", response_model=ConfigVersionDetail)
async def publish_version(
    version_id: int, session: SessionDep, actor: RequireEditor
) -> ConfigVersionDetail:
    version = await publish_service.publish(session, version_id=version_id, actor=actor)
    return ConfigVersionDetail.model_validate(version)


@router.post("/versions/{version_id}/rollback", response_model=ConfigVersionDetail)
async def rollback_version(
    version_id: int, session: SessionDep, actor: RequireEditor
) -> ConfigVersionDetail:
    version = await publish_service.rollback_to(session, version_id=version_id, actor=actor)
    return ConfigVersionDetail.model_validate(version)


@router.get("/diff", response_model=DiffResponse)
async def diff_versions(
    from_version_id: int, to_version_id: int, session: SessionDep, _: RequireEditor
) -> DiffResponse:
    source = await service.get_version(session, from_version_id)
    target = await service.get_version(session, to_version_id)
    changes = diff_payloads(source.payload, target.payload)
    return DiffResponse(
        from_version_id=from_version_id,
        to_version_id=to_version_id,
        changes=changes,
        protected_paths=protected_paths_in(changes, publish_service.PROTECTED_CONFIG_PATHS),
    )
