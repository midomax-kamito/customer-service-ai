"""Each of the six phase-07 alert rules: fires at its threshold, stays quiet
below it, and the cooldown suppresses a repeat within its window."""

from datetime import timedelta
from decimal import Decimal

from src.channels.handoff_models import HandoffEvent
from src.channels.models import CHANNEL_MESSENGER
from src.core.redis_client import get_redis
from src.core.time_utils import local_date, utc_now
from src.usage.models import ChannelDailyUsage
from src.worker.tasks import alert_rules, monitor_alerts
from tests.factories import build_config, make_conversation


async def test_worker_heartbeat_silent_on_first_run(fake_redis):
    assert await alert_rules.check_worker_heartbeat(build_config().alerts) is None


async def test_worker_heartbeat_fires_after_a_stale_gap(fake_redis):
    cfg = build_config(**{"alerts.worker_heartbeat_stale_minutes": 5}).alerts
    stale_at = utc_now() - timedelta(minutes=30)
    await get_redis().set(alert_rules.WORKER_ALIVE_REDIS_KEY, stale_at.isoformat())

    hit = await alert_rules.check_worker_heartbeat(cfg)

    assert hit is not None
    assert hit[0] == "worker_heartbeat"


async def test_worker_heartbeat_quiet_within_threshold(fake_redis):
    cfg = build_config(**{"alerts.worker_heartbeat_stale_minutes": 30}).alerts
    recent = utc_now() - timedelta(minutes=1)
    await get_redis().set(alert_rules.WORKER_ALIVE_REDIS_KEY, recent.isoformat())

    assert await alert_rules.check_worker_heartbeat(cfg) is None


async def test_webhook_errors_quiet_below_threshold(fake_redis):
    cfg = build_config(**{"alerts.webhook_error_threshold": 5}).alerts
    await alert_rules.record_webhook_error("meta", 300)

    assert await alert_rules.check_webhook_errors(cfg) is None


async def test_webhook_errors_fires_at_threshold(fake_redis):
    cfg = build_config(**{"alerts.webhook_error_threshold": 3}).alerts
    for _ in range(3):
        await alert_rules.record_webhook_error("meta", 300)

    hit = await alert_rules.check_webhook_errors(cfg)

    assert hit is not None
    assert hit[0] == "webhook_errors"


async def test_webhook_errors_rejects_unknown_source(fake_redis):
    """Only the sources with a real handler in this codebase count."""
    await alert_rules.record_webhook_error("carrier-pigeon", 300)
    cfg = build_config(**{"alerts.webhook_error_threshold": 1}).alerts

    assert await alert_rules.check_webhook_errors(cfg) is None


async def test_daily_cost_quiet_below_threshold(session, seeded):
    config = build_config(**{"alerts.daily_llm_cost_threshold_vnd": 100_000.0})
    session.add(
        ChannelDailyUsage(
            workspace_id=1,
            channel_id=seeded["channel"].id,
            usage_date=local_date(tz_name=config.general.timezone),
            cost_vnd=Decimal("50000"),
        )
    )
    await session.commit()

    assert await alert_rules.check_daily_llm_cost(session, config) is None


async def test_daily_cost_fires_over_threshold(session, seeded):
    config = build_config(**{"alerts.daily_llm_cost_threshold_vnd": 10_000.0})
    session.add(
        ChannelDailyUsage(
            workspace_id=1,
            channel_id=seeded["channel"].id,
            usage_date=local_date(tz_name=config.general.timezone),
            cost_vnd=Decimal("999999"),
        )
    )
    await session.commit()

    hit = await alert_rules.check_daily_llm_cost(session, config)

    assert hit is not None
    assert hit[0] == "daily_llm_cost"


def test_disk_usage_fires_when_threshold_is_at_the_floor():
    """1% ceiling means "always over" on any real disk — a deterministic way
    to exercise the firing branch without mocking `shutil.disk_usage`, which
    would stop testing against the CI runner's actual disk."""
    cfg = build_config(**{"alerts.disk_usage_threshold_pct": 1.0}).alerts

    hit = alert_rules.check_disk_usage(cfg)

    assert hit is not None
    assert hit[0] == "disk_usage"


def test_disk_usage_quiet_when_threshold_is_the_ceiling():
    cfg = build_config(**{"alerts.disk_usage_threshold_pct": 100.0}).alerts

    assert alert_rules.check_disk_usage(cfg) is None


async def test_meta_token_expiry_fires_within_window(session, seeded):
    seeded["channel"].type = CHANNEL_MESSENGER
    seeded["channel"].token_expires_at = utc_now() + timedelta(days=2)
    await session.commit()
    config = build_config(**{"channels.token_expiry_warning_days": 7})

    hit = await alert_rules.check_meta_token_expiry(session, config)

    assert hit is not None
    assert hit[0] == "meta_token_expiry"


async def test_meta_token_expiry_quiet_when_far_out(session, seeded):
    seeded["channel"].token_expires_at = utc_now() + timedelta(days=90)
    await session.commit()
    config = build_config(**{"channels.token_expiry_warning_days": 7})

    assert await alert_rules.check_meta_token_expiry(session, config) is None


async def test_meta_token_expiry_ignores_disabled_channels(session, seeded):
    seeded["channel"].token_expires_at = utc_now() + timedelta(days=1)
    seeded["channel"].is_enabled = False
    await session.commit()
    config = build_config(**{"channels.token_expiry_warning_days": 7})

    assert await alert_rules.check_meta_token_expiry(session, config) is None


async def test_handoff_rate_quiet_below_minimum_sample(session, seeded):
    await make_conversation(session, seeded["channel"])
    await session.commit()
    config = build_config(
        **{"alerts.handoff_rate_min_conversations": 5, "alerts.handoff_rate_threshold_pct": 0.0}
    )

    assert await alert_rules.check_handoff_rate(session, config) is None


async def test_handoff_rate_fires_over_threshold(session, seeded):
    config = build_config(
        **{"alerts.handoff_rate_min_conversations": 1, "alerts.handoff_rate_threshold_pct": 40.0}
    )
    plain = await make_conversation(session, seeded["channel"])
    handed = await make_conversation(session, seeded["channel"])
    session.add(HandoffEvent(workspace_id=1, conversation_id=handed.id, triggered_by="tool"))
    await session.commit()

    hit = await alert_rules.check_handoff_rate(session, config)

    assert hit is not None
    assert hit[0] == "handoff_rate"
    assert plain.id != handed.id


async def test_handoff_rate_quiet_when_no_handoffs(session, seeded):
    config = build_config(
        **{"alerts.handoff_rate_min_conversations": 1, "alerts.handoff_rate_threshold_pct": 10.0}
    )
    await make_conversation(session, seeded["channel"])
    await session.commit()

    assert await alert_rules.check_handoff_rate(session, config) is None


async def test_handoff_rate_ignores_handoffs_outside_the_population(session, seeded):
    """H-4: numerator and denominator must draw from the SAME population —
    conversations CREATED in the window, non-sandbox. A handoff on an OLD
    conversation (created before the window) or on a SANDBOX conversation must
    not inflate the rate; previously neither was filtered, so the rate could
    exceed 100%."""
    config = build_config(
        **{"alerts.handoff_rate_min_conversations": 1, "alerts.handoff_rate_threshold_pct": 40.0}
    )
    old_created = utc_now() - timedelta(days=10)

    in_window = await make_conversation(session, seeded["channel"])
    old_conversation = await make_conversation(session, seeded["channel"])
    old_conversation.created_at = old_created
    sandbox_conversation = await make_conversation(session, seeded["channel"], is_sandbox=True)

    session.add_all(
        [
            HandoffEvent(workspace_id=1, conversation_id=old_conversation.id, triggered_by="tool"),
            HandoffEvent(
                workspace_id=1, conversation_id=sandbox_conversation.id, triggered_by="tool"
            ),
        ]
    )
    await session.commit()

    hit = await alert_rules.check_handoff_rate(session, config)

    # Denominator counts only `in_window` (1 conversation); neither handoff
    # belongs to it, so the rate is 0% — below the 40% threshold.
    assert hit is None
    assert in_window.id is not None


async def test_cooldown_suppresses_a_repeat_within_the_window(fake_redis):
    first = await monitor_alerts._should_notify("disk_usage", cooldown_minutes=60)
    second = await monitor_alerts._should_notify("disk_usage", cooldown_minutes=60)

    assert first is True
    assert second is False


async def test_cooldown_is_scoped_per_rule(fake_redis):
    await monitor_alerts._should_notify("disk_usage", cooldown_minutes=60)
    other_rule = await monitor_alerts._should_notify("webhook_errors", cooldown_minutes=60)

    assert other_rule is True


async def test_monitor_alerts_task_fires_and_reports_evaluated_rules(seeded, fake_published_config):
    """End-to-end: the scheduled task itself evaluates all six rules against a
    published config and reports which ones fired. Disk usage is forced to
    fire (see the unit test above for why); everything else stays quiet
    against a freshly seeded, near-empty workspace.
    """
    await fake_published_config(**{"alerts.disk_usage_threshold_pct": 1.0})

    result = await monitor_alerts.monitor_alerts()

    assert result["fired"] == ["disk_usage"]
    assert result["evaluated"] >= 1


async def test_monitor_alerts_task_is_a_no_op_when_disabled(seeded, fake_published_config):
    await fake_published_config(**{"alerts.enabled": False, "alerts.disk_usage_threshold_pct": 1.0})

    result = await monitor_alerts.monitor_alerts()

    assert result == {"skipped": "disabled"}


async def test_failed_delivery_releases_the_cooldown_so_the_next_run_can_retry(
    seeded, fake_published_config, fake_redis
):
    """M-1: the seeded default config has no `handoff.notify_targets`, so
    `deliver()` always returns `delivered=False` (`RESULT_NO_TARGETS`). The
    first run must not leave the cooldown key behind — otherwise a disk-full
    condition whose FIRST page failed to send goes silent for
    `cooldown_minutes` instead of retrying on the very next scheduled run."""
    await fake_published_config(**{"alerts.disk_usage_threshold_pct": 1.0})

    first = await monitor_alerts.monitor_alerts()
    assert first["fired"] == ["disk_usage"]
    assert await get_redis().get(f"{monitor_alerts._COOLDOWN_KEY_PREFIX}disk_usage") is None

    # Cooldown was released, so the very next run reclaims it and fires again
    # instead of being suppressed for an hour by a claim nothing delivered on.
    second = await monitor_alerts.monitor_alerts()
    assert second["fired"] == ["disk_usage"]
