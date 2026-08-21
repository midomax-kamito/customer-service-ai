"""Telegram bot notifier.

Chosen over email on 2026-08-21 for one reason that matters operationally: it
needs a bot token and a chat id, and nothing else. No SMTP relay to configure, no
deliverability to debug, no spam folder to lose a handoff in. Staff get a phone
buzz within a second of the bot stepping aside.

The token is a secret (`TELEGRAM_BOT_TOKEN`); WHO gets told is config
(`handoff.notify_targets`), so adding a person is a config publish, not a deploy.
"""

import logging

import httpx

from src.app.settings import get_settings
from src.channels.notify.base import HandoffNotification

logger = logging.getLogger(__name__)

NOTIFIER_TYPE = "telegram"
_TIMEOUT_SECONDS = 10.0
# Telegram rejects anything longer; truncating beats a 400 that drops the alert.
_MAX_TEXT_CHARS = 4096

RESULT_NOT_CONFIGURED = "telegram_token_missing"
RESULT_SENT = "sent"


class TelegramNotifier:
    type = NOTIFIER_TYPE

    def __init__(self, template: str, client: httpx.AsyncClient | None = None) -> None:
        self._template = template
        self._client = client

    async def send(self, target: str, notification: HandoffNotification) -> str:
        """`target` is a Telegram chat id (a user, a group, or a channel)."""
        settings = get_settings()
        token = settings.telegram_bot_token
        if not token:
            # Honest rather than optimistic: the cron will keep retrying, and an
            # operator reading `notify_result` learns exactly what to fix.
            logger.error("telegram_bot_token_missing")
            return RESULT_NOT_CONFIGURED

        url = f"{settings.telegram_api_base.rstrip('/')}/bot{token}/sendMessage"
        payload = {
            "chat_id": target,
            "text": notification.render(self._template)[:_MAX_TEXT_CHARS],
            "disable_web_page_preview": True,
        }

        try:
            if self._client is not None:
                response = await self._client.post(url, json=payload)
            else:
                async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
                    response = await client.post(url, json=payload)
        except httpx.HTTPError as exc:
            logger.error("telegram_notify_failed", extra={"error": str(exc)})
            return f"error:{type(exc).__name__}"

        if response.status_code >= 400:
            # Never log the URL — it contains the bot token.
            logger.error(
                "telegram_notify_rejected", extra={"status": response.status_code}
            )
            return f"http_{response.status_code}"

        return RESULT_SENT
