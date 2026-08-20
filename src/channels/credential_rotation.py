"""Encryption key rotation for stored channel credentials (H7).

Rotating means: prepend a new key to `APP_ENCRYPTION_KEYS`, restart, then run
this. Every row still encrypted under an older ring position is decrypted with
whichever old key works and re-encrypted under the new one.

This exists as tested code rather than a runbook step on purpose — key rotation
happens during incidents, which is the worst time to be improvising SQL.
"""

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.channels.models import Channel
from src.core.crypto import current_key_version, rotate

logger = logging.getLogger(__name__)


async def rotate_channel_credentials(session: AsyncSession) -> dict[str, int]:
    """Re-encrypt every stale credential blob under the current primary key.

    Returns a summary: how many rows were examined, rotated and failed. Failures
    are logged and skipped rather than aborting the batch, so one unreadable row
    cannot block rotating the rest.
    """
    target_version = current_key_version()

    stmt = select(Channel).where(
        Channel.credentials_encrypted.is_not(None),
        Channel.key_version < target_version,
    )
    stale = list((await session.execute(stmt)).scalars().all())

    rotated = 0
    failed = 0
    for channel in stale:
        try:
            channel.credentials_encrypted, channel.key_version = rotate(
                channel.credentials_encrypted
            )
            rotated += 1
        except Exception as exc:
            failed += 1
            logger.error(
                "credential_rotation_failed",
                extra={"channel_id": channel.id, "error": str(exc)},
            )

    await session.flush()
    logger.info(
        "credential_rotation_done",
        extra={
            "examined": len(stale),
            "rotated": rotated,
            "failed": failed,
            "key_version": target_version,
        },
    )
    return {"examined": len(stale), "rotated": rotated, "failed": failed}
