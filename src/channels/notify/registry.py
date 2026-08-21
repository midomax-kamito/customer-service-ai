"""`notify_target.type` -> notifier, and the fan-out across every target.

Delivery is all-or-something, never all-or-nothing: three chat ids where one is
wrong should still reach the other two. `deliver` therefore reports per-target
results and only calls the whole thing a failure when NOTHING got through — that
distinction is what the recovery cron uses to decide whether to try again.
"""

import logging

from src.channels.notify.base import HandoffNotification
from src.channels.notify.telegram_notifier import NOTIFIER_TYPE as TELEGRAM_TYPE
from src.channels.notify.telegram_notifier import TelegramNotifier
from src.config.channel_sections import NotifyTarget

logger = logging.getLogger(__name__)

RESULT_NO_TARGETS = "no_targets_configured"


def build_notifier(kind: str, template: str):
    if kind == TELEGRAM_TYPE:
        return TelegramNotifier(template)
    return None


async def deliver(
    targets: list[NotifyTarget], notification: HandoffNotification, template: str
) -> tuple[bool, str]:
    """Send to every enabled target. Returns `(any_delivered, result_summary)`."""
    active = [t for t in targets if t.enabled]
    if not active:
        return False, RESULT_NO_TARGETS

    results: list[str] = []
    delivered = False

    for target in active:
        notifier = build_notifier(target.type, template)
        if notifier is None:
            logger.warning("notifier_type_unknown", extra={"type": target.type})
            results.append(f"{target.type}=unsupported")
            continue
        outcome = await notifier.send(target.target, notification)
        results.append(f"{target.type}={outcome}")
        if outcome == "sent":
            delivered = True

    return delivered, ";".join(results)
