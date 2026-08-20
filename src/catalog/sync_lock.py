"""One catalogue sync at a time, enforced by a Postgres advisory lock.

M19: the cron, the admin "sync now" button and the webhook can all fire within
the same minute. Two full syncs overlapping is not merely wasteful — the second
one's `mark_missing_inactive` would run against a half-written `synced_at`
stamp and hide most of the shop.

An advisory lock, not a row lock or a Redis key: it is held by a session, it is
released automatically if the process dies, and it needs no table of its own.
Redis was rejected because a lock that evaporates on eviction is not a lock.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Arbitrary but fixed namespace for this project's advisory locks. Recorded here
# so a future lock picks a different number instead of colliding silently.
LOCK_NAMESPACE_CATALOG_SYNC = 0x0C47_0100

_TRY_LOCK = text("SELECT pg_try_advisory_lock(:key) AS acquired")
_UNLOCK = text("SELECT pg_advisory_unlock(:key)")


def lock_key(workspace_id: int) -> int:
    return LOCK_NAMESPACE_CATALOG_SYNC + workspace_id


@asynccontextmanager
async def catalog_sync_lock(session: AsyncSession, workspace_id: int = 1) -> AsyncIterator[bool]:
    """Yield True when this run holds the lock, False when someone else does.

    The caller decides what a False means; for sync it means "log a skipped run
    and return", never "wait" — a queued-up backlog of syncs helps nobody.
    """
    key = lock_key(workspace_id)
    acquired = bool((await session.execute(_TRY_LOCK, {"key": key})).scalar())
    if not acquired:
        logger.info("catalog_sync_lock_busy", extra={"workspace_id": workspace_id})
        yield False
        return
    try:
        yield True
    finally:
        try:
            await session.execute(_UNLOCK, {"key": key})
        except Exception as exc:
            # The lock dies with the session anyway; losing the release is not
            # worth masking the original error.
            logger.warning("catalog_sync_unlock_failed", extra={"error": str(exc)})
