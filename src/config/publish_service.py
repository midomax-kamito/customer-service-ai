"""Publishing a config version, and the permission gate around it.

C4 lives here. `PROTECTED_CONFIG_PATHS` is a module constant and deliberately NOT
part of `AgentConfig`: if the protected list were itself config, an `editor`
could publish a change that removes the protection and then publish anything.
This is a security boundary, so it is the one place where a business-ish value is
allowed to be code.
"""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.models import ROLE_ADMIN, AppUser
from src.channels.models import Workspace
from src.config.diff import diff_payloads, protected_paths_in
from src.config.models import (
    ACTION_PUBLISH,
    ACTION_ROLLBACK,
    STATUS_ARCHIVED,
    STATUS_DRAFT,
    STATUS_PUBLISHED,
    AgentConfigVersion,
)
from src.config.resolver import invalidate
from src.config.service import get_published, get_version, next_version_no, record_audit
from src.core.errors import ConflictError, ForbiddenError
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

# Publishing a change to any of these requires role `admin`. Editors may still
# draft them — the gate is on publish, where the change becomes live money.
PROTECTED_CONFIG_PATHS: set[str] = {
    "payment.*",
    "orders.push_to_haravan",
    "orders.haravan_push_trigger",
    "llm.model",
    "llm.provider",
}

# Changing where customer money lands deserves a signal outside the admin UI,
# because the attacker in the C4 scenario is a user with admin-panel access.
ALERT_ON_CHANGE: set[str] = {"payment.account_number", "payment.bank_code"}


def _alert_paths(changes: list[dict[str, Any]]) -> list[str]:
    return [c["path"] for c in changes if c["path"] in ALERT_ON_CHANGE]


def _emit_out_of_band_alert(paths: list[str], actor: AppUser | None, version_id: int) -> None:
    """Out-of-band notification for money-routing changes.

    Phase 05 replaces this with the configurable `Notifier` (email / Telegram /
    Zalo per `handoff.notify_targets`). Until then it is a CRITICAL structured
    log line, which the deployment already ships off-host.
    """
    logger.critical(
        "config_payment_route_changed",
        extra={
            "paths": paths,
            "actor_user_id": actor.id if actor else None,
            "config_version_id": version_id,
        },
    )


async def publish(session: AsyncSession, *, version_id: int, actor: AppUser) -> AgentConfigVersion:
    """Make a draft live.

    Order matters: the C4 role check runs *before* the row lock, so a rejected
    publish never holds the workspace lock while it fails.
    """
    version = await get_version(session, version_id)
    if version.status == STATUS_PUBLISHED:
        raise ConflictError("Version này đang được publish", code="already_published")
    if version.status == STATUS_ARCHIVED:
        raise ConflictError(
            "Version đã archive — dùng rollback để đưa nội dung này trở lại",
            code="archived_version",
        )

    current = await get_published(session, version.workspace_id)
    changes = diff_payloads(current.payload if current else {}, version.payload)

    blocked = protected_paths_in(changes, PROTECTED_CONFIG_PATHS)
    if blocked and actor.role != ROLE_ADMIN:
        raise ForbiddenError(
            "Cần quyền admin để publish thay đổi ở: " + ", ".join(sorted(blocked)),
            code="protected_config_path",
        )

    # Serialise concurrent publishes for this workspace.
    await session.execute(
        select(Workspace.id).where(Workspace.id == version.workspace_id).with_for_update()
    )

    if current is not None and current.id != version.id:
        current.status = STATUS_ARCHIVED

    version.status = STATUS_PUBLISHED
    version.published_at = utc_now()
    version.published_by = actor.id

    await record_audit(
        session,
        workspace_id=version.workspace_id,
        version=version,
        action=ACTION_PUBLISH,
        actor=actor,
        changes=changes,
    )
    await session.flush()
    await invalidate(version.workspace_id)

    alerts = _alert_paths(changes)
    if alerts:
        _emit_out_of_band_alert(alerts, actor, version.id)

    return version


async def rollback_to(
    session: AsyncSession, *, version_id: int, actor: AppUser
) -> AgentConfigVersion:
    """Return to an older payload by cloning it forward, never by editing history.

    The old row keeps its payload and its status; what goes live is a brand new
    version whose `parent_version_id` points at the target, so the audit trail
    reads "we went back to v7" instead of losing v9 entirely.
    """
    target = await get_version(session, version_id)

    clone = AgentConfigVersion(
        workspace_id=target.workspace_id,
        version_no=await next_version_no(session, target.workspace_id),
        status=STATUS_DRAFT,
        name=f"Rollback về v{target.version_no}",
        payload=target.payload,
        parent_version_id=target.id,
        note=f"Rollback về version {target.version_no}",
        created_by=actor.id,
    )
    session.add(clone)
    await session.flush()

    published = await publish(session, version_id=clone.id, actor=actor)
    await record_audit(
        session,
        workspace_id=target.workspace_id,
        version=published,
        action=ACTION_ROLLBACK,
        actor=actor,
    )
    return published
