"""One turn at a time per conversation.

M17 — three properties, each of which a naive lock gets wrong:

* **TTL longer than the slowest turn**, so a worker that dies does not freeze the
  conversation forever. `runtime.conversation_lock_ttl_seconds`.
* **Renewed while the turn runs**, so a genuinely slow turn is not evicted
  mid-stream by its own TTL. `runtime.conversation_lock_renew_seconds`.
* **Released only by its owner.** A blind `DEL` would let a turn that already
  timed out delete the lock the NEXT turn is holding. The delete is a Lua compare
  and swap on a random token.

Not acquiring the lock is not an error: the caller writes the message to the
database and lets the in-flight turn pick it up (see `pending_messages`).
"""

import logging
import secrets
from contextlib import asynccontextmanager

from redis.asyncio import Redis

from src.config.schemas import AgentConfig
from src.core.redis_client import get_redis

logger = logging.getLogger(__name__)

LOCK_PREFIX = "conv-lock:"

# Delete only if the value is still ours.
_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""
# Extend only if the value is still ours.
_RENEW_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""


class ConversationBusy(RuntimeError):
    """Another turn holds the lock. Not a failure — the message queues up."""


class ConversationLock:
    def __init__(self, redis: Redis, key: str, token: str, ttl: int) -> None:
        self._redis = redis
        self._key = key
        self._token = token
        self._ttl = ttl

    async def _owns(self) -> bool:
        return await self._redis.get(self._key) == self._token

    async def renew(self) -> bool:
        try:
            return bool(await self._redis.eval(_RENEW_SCRIPT, 1, self._key, self._token, self._ttl))
        except Exception:  # noqa: BLE001
            # See `release` for why a non-atomic fallback is acceptable here.
            try:
                if await self._owns():
                    await self._redis.expire(self._key, self._ttl)
                    return True
            except Exception:  # noqa: BLE001
                logger.warning("conversation_lock_renew_failed", extra={"key": self._key})
            return False

    async def release(self) -> None:
        try:
            await self._redis.eval(_RELEASE_SCRIPT, 1, self._key, self._token)
            return
        except Exception:  # noqa: BLE001
            pass

        # Fallback for servers without Lua (fakeredis in the test suite, and some
        # managed Redis tiers that disable EVAL). Read-compare-delete has a
        # theoretical race: our TTL could expire between the GET and the DEL, and
        # we would then delete the NEXT turn's lock. Leaving the key behind
        # instead is worse — it freezes the conversation for a full TTL — and the
        # window is microseconds against a 90-second lease.
        try:
            if await self._owns():
                await self._redis.delete(self._key)
        except Exception:  # noqa: BLE001
            logger.warning("conversation_lock_release_failed", extra={"key": self._key})


@asynccontextmanager
async def conversation_lock(conversation_id, config: AgentConfig):
    """Hold the turn lock, or raise `ConversationBusy`.

    Redis being unreachable does NOT block the turn. A conversation lock is a
    concurrency optimisation, not a correctness boundary — the oversell defence
    is `SELECT ... FOR UPDATE` in Postgres, which does not depend on Redis. Fail
    open here, fail closed where money is involved.
    """
    ttl = config.runtime.conversation_lock_ttl_seconds
    key = f"{LOCK_PREFIX}{conversation_id}"
    token = secrets.token_urlsafe(16)
    redis = get_redis()

    try:
        acquired = await redis.set(key, token, nx=True, ex=ttl)
    except Exception:  # noqa: BLE001
        logger.warning(
            "conversation_lock_unavailable",
            extra={"conversation_id": str(conversation_id)},
        )
        yield None
        return

    if not acquired:
        raise ConversationBusy(str(conversation_id))

    lock = ConversationLock(redis, key, token, ttl)
    try:
        yield lock
    finally:
        await lock.release()
