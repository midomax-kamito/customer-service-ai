"""Delete stale preview conversations (C2 housekeeping).

Preview chats run the production pipeline, so they leave messages, sandbox
reservations and `llm_usage` rows behind. The dashboard already excludes them,
but excluded rows still accumulate — and a table that only ever grows behind a
filter is how a "why is the dashboard slow" ticket gets written six months from
now.

Only `is_sandbox` conversations are ever touched. The cascade on
`message.conversation_id` removes their turns; `llm_usage.conversation_id` is
`SET NULL`, so the spend LEDGER survives (the money was really spent) while the
transcript does not.

Retention is `limits.preview_retention_days` — a config value, changed by a
publish rather than a deploy.
"""

import logging
from datetime import timedelta

from sqlalchemy import delete, select

from src.channels.conversation_models import Conversation
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import utc_now
from src.worker.broker import broker

logger = logging.getLogger(__name__)


@broker.task(task_name="purge_preview_conversations", schedule=[{"cron": "20 3 * * *"}])
async def purge_preview_conversations() -> dict:
    async with SessionFactory() as session:
        try:
            config = await get_active_config(session)
            cutoff = utc_now() - timedelta(days=config.limits.preview_retention_days)
            doomed = list(
                (
                    await session.execute(
                        select(Conversation.id).where(
                            Conversation.is_sandbox.is_(True),
                            Conversation.created_at < cutoff,
                        )
                    )
                )
                .scalars()
                .all()
            )
            if doomed:
                await session.execute(
                    delete(Conversation).where(Conversation.id.in_(doomed))
                )
            await session.commit()
        except Exception:
            await session.rollback()
            logger.exception("purge_preview_conversations_failed")
            raise

    logger.info("preview_conversations_purged", extra={"count": len(doomed)})
    return {"purged": len(doomed)}
