"""The notifier contract, plus the message a notifier sends.

Kept separate from any concrete sender so that adding email or Zalo later is a
new module and a config row — nothing here changes.

A notifier NEVER raises. Delivery is best-effort by design: the customer has
already been told a human is coming, the `handoff_event` row is already the
record, and an SMTP outage must not turn into a failed customer turn. Failures
come back as a result string that lands in `handoff_event.notify_result`, which
is what the recovery cron reads.
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class HandoffNotification:
    """What a human needs to know, with nothing they should not see.

    Deliberately carries no message text: notifications travel through third
    parties (Telegram servers, mail relays), and the customer's words are not
    theirs to hold. Whoever picks this up opens the conversation in the admin.
    """

    event_id: int
    conversation_id: str
    channel_type: str
    reason: str
    triggered_by: str
    customer: str = ""

    def render(self, template: str) -> str:
        try:
            return template.format(
                event_id=self.event_id,
                conversation_id=self.conversation_id,
                channel_type=self.channel_type,
                reason=self.reason,
                triggered_by=self.triggered_by,
                customer=self.customer or "chưa rõ",
            )
        except (KeyError, IndexError, ValueError):
            # A template edited in the admin must never be able to break
            # notification delivery; fall back to something readable.
            return (
                f"Cần hỗ trợ: hội thoại {self.conversation_id} "
                f"({self.channel_type}) — {self.reason}"
            )


class Notifier(Protocol):
    """Sends one notification to one target. Returns a short result string."""

    type: str

    async def send(self, target: str, notification: HandoffNotification) -> str:
        ...
