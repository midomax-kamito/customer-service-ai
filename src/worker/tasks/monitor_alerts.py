"""Phase 07 step 9 — evaluate the six minimum ops alerts and page a human.

Reuses the `Notifier` fan-out P5 built for handoff (`channels.notify.registry`)
rather than a second delivery mechanism: same targets
(`config.handoff.notify_targets`), same `HandoffNotification.render()`, just a
different template (`config.alerts.alert_message_template`).

Cooldown, not "fire once and forget": a persistent condition (disk still full
five minutes later) must not page the same chat on every run. `_should_notify`
is a Redis SETNX-with-TTL per rule name — the first firing inside the cooldown
window wins, the rest are suppressed until it expires.
"""

import logging

from src.channels.notify.base import HandoffNotification
from src.channels.notify.registry import deliver
from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.redis_client import get_redis
from src.worker.broker import broker
from src.worker.tasks import alert_rules

logger = logging.getLogger(__name__)

_COOLDOWN_KEY_PREFIX = "alerts:cooldown:"


@broker.task(task_name="monitor_alerts", schedule=[{"cron": "*/5 * * * *"}])
async def monitor_alerts() -> dict:
    async with SessionFactory() as session:
        config = await get_active_config(session)
        cfg = config.alerts

        # The heartbeat check runs regardless of `cfg.enabled` — it is also
        # what stamps `WORKER_ALIVE_REDIS_KEY`, which `/metrics` reads.
        heartbeat_hit = await alert_rules.check_worker_heartbeat(cfg)

        if not cfg.enabled:
            return {"skipped": "disabled"}

        hits = [heartbeat_hit] if heartbeat_hit else []
        hits += [
            hit
            for hit in [
                await alert_rules.check_webhook_errors(cfg),
                await alert_rules.check_daily_llm_cost(session, config),
                alert_rules.check_disk_usage(cfg),
                await alert_rules.check_meta_token_expiry(session, config),
                await alert_rules.check_handoff_rate(session, config),
            ]
            if hit is not None
        ]

    fired = []
    for rule_name, message in hits:
        if not await _should_notify(rule_name, cfg.cooldown_minutes):
            logger.info("alert_suppressed_by_cooldown", extra={"rule": rule_name})
            continue
        fired.append(rule_name)
        if not await _send(config, rule_name, message):
            # M-1: the cooldown was claimed above BEFORE we knew delivery
            # would work — SETNX has to run first so two racing workers don't
            # both fire. A failed send (Telegram down, no targets configured)
            # must not leave that claim in place: undo it so the NEXT run
            # (five minutes later) gets to retry immediately instead of
            # staying silent for `cooldown_minutes` because the FIRST attempt
            # happened to fail.
            await _release_cooldown(rule_name)

    return {"evaluated": len(hits), "fired": fired}


async def _should_notify(rule_name: str, cooldown_minutes: int) -> bool:
    key = f"{_COOLDOWN_KEY_PREFIX}{rule_name}"
    try:
        acquired = await get_redis().set(key, "1", ex=cooldown_minutes * 60, nx=True)
    except Exception:
        logger.warning("alert_cooldown_check_failed", extra={"rule": rule_name})
        # Redis down: fail open. An occasional duplicate page beats a
        # persistent condition going completely silent.
        return True
    return bool(acquired)


async def _release_cooldown(rule_name: str) -> None:
    key = f"{_COOLDOWN_KEY_PREFIX}{rule_name}"
    try:
        await get_redis().delete(key)
    except Exception:
        # Redis already looked unreachable if we get here (delivery itself
        # goes through Telegram's HTTP API, not Redis) — nothing more to do
        # than log; the cooldown will simply expire on its own TTL.
        logger.warning("alert_cooldown_release_failed", extra={"rule": rule_name})


async def _send(config, rule_name: str, message: str) -> bool:
    notification = HandoffNotification(
        event_id=0,
        conversation_id="-",
        channel_type="alerts",
        reason=message,
        triggered_by=rule_name,
    )
    delivered, result = await deliver(
        config.handoff.notify_targets, notification, config.alerts.alert_message_template
    )
    if delivered:
        logger.warning("alert_fired", extra={"rule": rule_name, "result": result})
    else:
        # NOT `"message"`: that key is reserved on a LogRecord, and passing it
        # through `extra` raises KeyError inside logging itself — which would
        # crash the alert path at exactly the moment an alert failed to send.
        logger.error(
            "alert_notify_undelivered",
            extra={"rule": rule_name, "alert_text": message, "result": result},
        )
    return delivered
