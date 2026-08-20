"""Idempotent bootstrap: workspace, web channel, first admin, config version 1.

Safe to run repeatedly — every step checks for what it would create. Run it after
`alembic upgrade head`:

    python -m scripts.seed
"""

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app.settings import get_settings
from src.auth.models import ROLE_ADMIN, AppUser
from src.channels.models import CHANNEL_WEB, Channel, Workspace
from src.config.defaults import build_default_config
from src.config.models import STATUS_PUBLISHED, AgentConfigVersion
from src.core.db import SessionFactory, engine
from src.core.logging import configure_logging
from src.core.password import hash_password
from src.core.time_utils import utc_now

logger = logging.getLogger("seed")

WORKSPACE_ID = 1


async def ensure_workspace(session: AsyncSession) -> Workspace:
    workspace = await session.get(Workspace, WORKSPACE_ID)
    if workspace is None:
        workspace = Workspace(id=WORKSPACE_ID, name="Shop mặc định", is_active=True)
        session.add(workspace)
        await session.flush()
        logger.info("seed_workspace_created")
    return workspace


async def ensure_web_channel(session: AsyncSession) -> Channel:
    stmt = select(Channel).where(Channel.workspace_id == WORKSPACE_ID, Channel.type == CHANNEL_WEB)
    channel = (await session.execute(stmt)).scalar_one_or_none()
    if channel is None:
        channel = Channel(workspace_id=WORKSPACE_ID, type=CHANNEL_WEB, name="Web widget")
        session.add(channel)
        await session.flush()
        logger.info("seed_web_channel_created")
    return channel


async def ensure_admin(session: AsyncSession) -> AppUser:
    settings = get_settings()
    email = settings.admin_email.lower().strip()

    user = (
        await session.execute(select(AppUser).where(AppUser.email == email))
    ).scalar_one_or_none()
    if user is None:
        user = AppUser(
            workspace_id=WORKSPACE_ID,
            email=email,
            password_hash=hash_password(settings.admin_password),
            full_name="Administrator",
            role=ROLE_ADMIN,
        )
        session.add(user)
        await session.flush()
        logger.info("seed_admin_created", extra={"email": email})
    return user


async def ensure_published_config(session: AsyncSession, actor: AppUser) -> AgentConfigVersion:
    stmt = select(AgentConfigVersion).where(
        AgentConfigVersion.workspace_id == WORKSPACE_ID,
        AgentConfigVersion.status == STATUS_PUBLISHED,
    )
    version = (await session.execute(stmt)).scalar_one_or_none()
    if version is not None:
        return version

    version = AgentConfigVersion(
        workspace_id=WORKSPACE_ID,
        version_no=1,
        status=STATUS_PUBLISHED,
        name="Cấu hình khởi tạo",
        payload=build_default_config().model_dump(mode="json"),
        note=(
            "Seed từ prompt v2 của dự án cũ. "
            "Model id và đơn giá là placeholder — verify ở Phase 03."
        ),
        created_by=actor.id,
        published_at=utc_now(),
        published_by=actor.id,
    )
    session.add(version)
    await session.flush()
    logger.info("seed_config_published", extra={"version_no": 1})
    return version


async def seed() -> None:
    async with SessionFactory() as session:
        await ensure_workspace(session)
        await ensure_web_channel(session)
        admin = await ensure_admin(session)
        await ensure_published_config(session, admin)
        await session.commit()
    logger.info("seed_done")


async def main() -> None:
    configure_logging(get_settings().log_level)
    try:
        await seed()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
