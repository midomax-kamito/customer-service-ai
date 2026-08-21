"""M22 — compare the daily counter against the ledger. Never rewrite it.

The original plan had a `rollup_usage` cron that recomputed
`channel_daily_usage` from `llm_usage`. That is a second writer on a counter the
realtime path already maintains, and two writers on one counter is how spend gets
double-counted.

So this job READS both and alerts on a mismatch. If the numbers disagree, the
realtime upsert has a bug, and quietly overwriting the evidence would hide it.
The counter stays as the single source; this is the smoke detector.
"""

import logging
from datetime import timedelta

from sqlalchemy import func, select

from src.config.resolver import get_active_config
from src.core.db import SessionFactory
from src.core.time_utils import local_date, utc_now
from src.usage.models import ChannelDailyUsage, LlmUsage
from src.worker.broker import broker

logger = logging.getLogger(__name__)

# Rounding between the two paths is possible; only flag a real divergence.
TOLERANCE_TOKENS = 10


@broker.task(task_name="reconcile_usage", schedule=[{"cron": "15 1 * * *"}])
async def reconcile_usage() -> dict:
    """Check yesterday, once the day is closed in the display timezone."""
    async with SessionFactory() as session:
        config = await get_active_config(session)
        target_date = local_date(utc_now() - timedelta(days=1), tz_name=config.general.timezone)

        counters = (
            (
                await session.execute(
                    select(ChannelDailyUsage).where(ChannelDailyUsage.usage_date == target_date)
                )
            )
            .scalars()
            .all()
        )

        mismatches = []
        for counter in counters:
            ledger = await session.execute(
                select(
                    func.coalesce(func.sum(LlmUsage.tokens_in), 0),
                    func.coalesce(func.sum(LlmUsage.tokens_out), 0),
                ).where(
                    LlmUsage.channel_id == counter.channel_id,
                    # `created_at` is UTC; the day boundary is the display
                    # timezone's, resolved through the same helper the counter used.
                    func.date(
                        func.timezone(config.general.timezone, LlmUsage.created_at)
                    )
                    == target_date,
                )
            )
            ledger_in, ledger_out = ledger.one()
            drift_in = abs(int(ledger_in) - counter.tokens_in)
            drift_out = abs(int(ledger_out) - counter.tokens_out)
            if drift_in > TOLERANCE_TOKENS or drift_out > TOLERANCE_TOKENS:
                mismatches.append(
                    {
                        "channel_id": counter.channel_id,
                        "counter": [counter.tokens_in, counter.tokens_out],
                        "ledger": [int(ledger_in), int(ledger_out)],
                    }
                )

    if mismatches:
        # ERROR, not a fix. The counter is the source of truth; a disagreement
        # means the realtime writer is wrong and needs a human.
        logger.error(
            "usage_counter_drift",
            extra={"date": str(target_date), "mismatches": mismatches},
        )
    return {"date": str(target_date), "checked": len(counters), "mismatches": len(mismatches)}
