"""Does a 5-field cron expression fire in the current minute?

Why this exists: taskiq's `LabelScheduleSource` reads a task's cron label once,
when the scheduler starts. A schedule that lives in the published config must be
changeable without a restart, so the task is scheduled at a fixed fine-grained
tick and asks this function whether the configured expression is actually due.

Supports the subset a config screen realistically produces: `*`, `a`, `a-b`,
`*/n`, `a-b/n` and comma lists, over the standard five fields. Day-of-month and
day-of-week are ORed when both are restricted, matching Vixie cron. Anything it
cannot parse returns True — refusing to sync because someone typed a stray
character is worse than syncing a bit too often, and the parse failure is logged.
"""

import logging
from datetime import datetime

from src.core.time_utils import display_tz, utc_now

logger = logging.getLogger(__name__)

# minute, hour, day-of-month, month, day-of-week
FIELD_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 6))


def _parse_field(spec: str, low: int, high: int) -> set[int]:
    values: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise ValueError("empty cron field part")
        step = 1
        if "/" in part:
            part, _, step_text = part.partition("/")
            step = int(step_text)
            if step < 1:
                raise ValueError("cron step must be >= 1")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            start_text, _, end_text = part.partition("-")
            start, end = int(start_text), int(end_text)
        else:
            start = end = int(part)
        if start < low or end > high or start > end:
            raise ValueError(f"cron field out of range: {part}")
        values.update(range(start, end + 1, step))
    return values


def cron_matches(expression: str, moment: datetime) -> bool:
    """True when `expression` fires during `moment`'s minute."""
    fields = expression.split()
    if len(fields) != 5:
        logger.warning("cron_expression_invalid", extra={"expression": expression})
        return True

    try:
        parsed = [
            _parse_field(spec, low, high)
            for spec, (low, high) in zip(fields, FIELD_RANGES, strict=True)
        ]
    except (ValueError, TypeError) as exc:
        logger.warning(
            "cron_expression_unparsed", extra={"expression": expression, "error": str(exc)}
        )
        return True

    minutes, hours, days, months, weekdays = parsed
    if moment.minute not in minutes or moment.hour not in hours or moment.month not in months:
        return False

    # cron weekday: 0 = Sunday. Python's weekday(): 0 = Monday.
    weekday = (moment.weekday() + 1) % 7
    dom_restricted = fields[2] != "*"
    dow_restricted = fields[4] != "*"

    if dom_restricted and dow_restricted:
        return moment.day in days or weekday in weekdays
    if dom_restricted:
        return moment.day in days
    if dow_restricted:
        return weekday in weekdays
    return True


def cron_matches_now(expression: str, tz_name: str | None = None) -> bool:
    """Same check against the display timezone — a shop's "3am" is local."""
    return cron_matches(expression, utc_now().astimezone(display_tz(tz_name)))
