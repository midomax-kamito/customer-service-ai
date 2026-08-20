"""The single source of "now" and of display timezone.

Rule for the whole project: never call `datetime.now()` bare. Every timestamp is
timezone-aware UTC; only presentation converts to the configured display zone.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

DEFAULT_DISPLAY_TZ = "Asia/Ho_Chi_Minh"


def utc_now() -> datetime:
    """Timezone-aware current UTC instant."""
    return datetime.now(UTC)


def utc_in(seconds: float = 0, minutes: float = 0, hours: float = 0) -> datetime:
    """UTC instant offset from now — for TTLs and expiry columns."""
    return utc_now() + timedelta(seconds=seconds, minutes=minutes, hours=hours)


def display_tz(tz_name: str | None = None) -> ZoneInfo:
    """Resolve the single global display timezone (M23: not per-workspace).

    Callers pass `config.general.timezone`; falls back to the project default so
    that logging paths never explode on a malformed config value.
    """
    try:
        return ZoneInfo(tz_name or DEFAULT_DISPLAY_TZ)
    except Exception:
        return ZoneInfo(DEFAULT_DISPLAY_TZ)


def to_display(moment: datetime, tz_name: str | None = None) -> datetime:
    """Convert a UTC instant to the display timezone for rendering."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(display_tz(tz_name))


def local_date(moment: datetime | None = None, tz_name: str | None = None):
    """Calendar date in display timezone — used for daily usage rollups."""
    return to_display(moment or utc_now(), tz_name).date()
