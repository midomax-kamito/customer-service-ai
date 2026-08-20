"""Config version reads and drafts, plus the shared audit helper.

The publish path — and the C4 permission gate that guards it — lives in
`publish_service.py`, split out to keep both modules under the 200-line ceiling.
"""

import logging
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.models import AppUser
from src.config.diff import diff_payloads
from src.config.models import (
    ACTION_CREATE_DRAFT,
    ACTION_UPDATE_DRAFT,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
    AgentConfigVersion,
    ConfigAuditLog,
)
from src.config.schemas import AgentConfig
from src.core.errors import ConflictError, NotFoundError
from src.core.pagination import PageParams, apply_sort, paginate

logger = logging.getLogger(__name__)


async def next_version_no(session: AsyncSession, workspace_id: int) -> int:
    stmt = select(func.coalesce(func.max(AgentConfigVersion.version_no), 0)).where(
        AgentConfigVersion.workspace_id == workspace_id
    )
    return int((await session.execute(stmt)).scalar_one()) + 1


async def record_audit(
    session: AsyncSession,
    *,
    workspace_id: int,
    version: AgentConfigVersion | None,
    action: str,
    actor: AppUser | None,
    changes: list[dict[str, Any]] | None = None,
) -> None:
    session.add(
        ConfigAuditLog(
            workspace_id=workspace_id,
            config_version_id=version.id if version else None,
            action=action,
            actor_user_id=actor.id if actor else None,
            diff_json=changes,
        )
    )


async def get_version(session: AsyncSession, version_id: int) -> AgentConfigVersion:
    version = await session.get(AgentConfigVersion, version_id)
    if version is None:
        raise NotFoundError("Không tìm thấy config version")
    return version


async def get_published(session: AsyncSession, workspace_id: int) -> AgentConfigVersion | None:
    stmt = select(AgentConfigVersion).where(
        AgentConfigVersion.workspace_id == workspace_id,
        AgentConfigVersion.status == STATUS_PUBLISHED,
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _list_statement(workspace_id: int, params: PageParams) -> Select:
    stmt = select(AgentConfigVersion).where(AgentConfigVersion.workspace_id == workspace_id)
    if params.q:
        stmt = stmt.where(AgentConfigVersion.name.ilike(f"%{params.q}%"))
    return apply_sort(
        stmt,
        AgentConfigVersion,
        params.sort,
        allowed={"version_no", "created_at", "published_at", "status"},
        default="-version_no",
    )


async def list_versions(
    session: AsyncSession, workspace_id: int, params: PageParams
) -> tuple[list[AgentConfigVersion], int]:
    """Server-side pagination — the admin list never ships the whole history."""
    return await paginate(session, _list_statement(workspace_id, params), params)


async def create_draft(
    session: AsyncSession,
    *,
    workspace_id: int,
    actor: AppUser | None,
    name: str | None = None,
    note: str | None = None,
    from_version_id: int | None = None,
) -> AgentConfigVersion:
    """New draft cloned from a given version, or from the published one."""
    source = (
        await get_version(session, from_version_id)
        if from_version_id
        else await get_published(session, workspace_id)
    )
    if source is None:
        raise NotFoundError("Không có config nguồn để tạo draft", code="no_source_config")

    draft = AgentConfigVersion(
        workspace_id=workspace_id,
        version_no=await next_version_no(session, workspace_id),
        status=STATUS_DRAFT,
        name=name or f"Draft từ v{source.version_no}",
        payload=source.payload,
        parent_version_id=source.id,
        note=note,
        created_by=actor.id if actor else None,
    )
    session.add(draft)
    await session.flush()
    await record_audit(
        session,
        workspace_id=workspace_id,
        version=draft,
        action=ACTION_CREATE_DRAFT,
        actor=actor,
    )
    return draft


async def update_draft(
    session: AsyncSession,
    *,
    version_id: int,
    payload: dict[str, Any],
    actor: AppUser | None,
    name: str | None = None,
    note: str | None = None,
) -> AgentConfigVersion:
    """Validate and store a draft payload. Published versions are immutable."""
    version = await get_version(session, version_id)
    if version.status != STATUS_DRAFT:
        raise ConflictError("Chỉ sửa được version ở trạng thái draft", code="not_a_draft")

    # Raises ValidationError -> 422 before anything is written.
    validated = AgentConfig.model_validate(payload)
    changes = diff_payloads(version.payload, validated.model_dump(mode="json"))

    version.payload = validated.model_dump(mode="json")
    if name is not None:
        version.name = name
    if note is not None:
        version.note = note

    await record_audit(
        session,
        workspace_id=version.workspace_id,
        version=version,
        action=ACTION_UPDATE_DRAFT,
        actor=actor,
        changes=changes,
    )
    return version
