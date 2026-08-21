"""Operational buttons on the Channels screen.

Separate from `channels/router.py`, which does CRUD. These four endpoints all
talk to Meta, and they exist because the alternative is an operator editing a
token, saving it, and finding out three days later — from a customer — that it
was wrong.

* **Kiểm tra kết nối** — `GET /me`. Answers "is this token alive and whose Page
  is it?" in one click.
* **Subscribe** — installs the app on the Page for the configured webhook fields.
  Without this, the endpoint is correct and Meta simply never calls it.
* **Secondary receivers** — lists the apps that may receive a thread. This is how
  the real Page Inbox app id is discovered rather than copied from a forum post,
  and it is why `handoff.messenger_takeover_app_id` is config.

Admin-only, all four: a page access token can send messages as the shop, so
these sit at the same trust level as setting the credential in the first place.
"""

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from src.auth.dependencies import RequireAdmin, SessionDep
from src.channels.adapter_registry import supports_outbound
from src.channels.meta.adapter_base import MetaAdapterBase
from src.channels.meta.send_errors import scrub_token
from src.channels.models import Channel
from src.config.resolver import get_active_config
from src.core.errors import AppError, NotFoundError
from src.core.time_utils import utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/channels", tags=["channels"])


class ConnectionCheck(BaseModel):
    ok: bool
    page_id: str = ""
    page_name: str = ""
    error: str = ""


class SubscribeResult(BaseModel):
    ok: bool
    fields: list[str] = []
    error: str = ""


class SecondaryReceiver(BaseModel):
    id: str
    name: str = ""


class ChannelNotMeta(AppError):
    def __init__(self) -> None:
        super().__init__("channel_not_meta", "Kênh này không nói chuyện với Meta", 400)


async def _meta_channel(session, channel_id: int) -> Channel:
    channel = await session.get(Channel, channel_id)
    if channel is None:
        raise NotFoundError("Không tìm thấy kênh")
    if not supports_outbound(channel.type):
        raise ChannelNotMeta()
    return channel


async def _api(session, channel: Channel):
    """Build a Send API client bound to this channel's stored credential."""
    # The channel's OWN workspace, not a constant: the takeover app id and the
    # graph host are per-workspace config, and defaulting to 1 would talk to
    # Meta with another tenant's settings.
    config = await get_active_config(session, channel.workspace_id)
    # `MetaAdapterBase` already knows how to decrypt and how to pick the host;
    # reusing it keeps one place where a token turns into a client.
    adapter = MetaAdapterBase(channel, config)
    return adapter.api(), config


@router.post("/{channel_id}/test-connection", response_model=ConnectionCheck)
async def test_connection(
    channel_id: int, session: SessionDep, _: RequireAdmin
) -> ConnectionCheck:
    channel = await _meta_channel(session, channel_id)
    try:
        api, _config = await _api(session, channel)
        async with api:
            data = await api.me()
    except Exception as exc:  # noqa: BLE001
        # Recorded on the row, not just returned: the next person to open the
        # screen should see the failure without clicking anything. Scrubbed
        # first — this string is persisted AND rendered in the admin UI.
        detail = scrub_token(str(exc))
        channel.last_error = detail[:500]
        channel.last_error_at = utc_now()
        await session.flush()
        logger.warning("channel_test_failed", extra={"channel_id": channel_id})
        return ConnectionCheck(ok=False, error=detail[:300])

    channel.last_error = None
    channel.last_error_at = None
    await session.flush()
    return ConnectionCheck(
        ok=True, page_id=str(data.get("id") or ""), page_name=str(data.get("name") or "")
    )


@router.post("/{channel_id}/subscribe", response_model=SubscribeResult)
async def subscribe_webhook(
    channel_id: int, session: SessionDep, _: RequireAdmin
) -> SubscribeResult:
    channel = await _meta_channel(session, channel_id)
    api, config = await _api(session, channel)
    fields = config.channels.webhook_subscribe_fields
    try:
        async with api:
            await api.subscribe_webhook(fields)
    except Exception as exc:  # noqa: BLE001
        logger.warning("channel_subscribe_failed", extra={"channel_id": channel_id})
        return SubscribeResult(ok=False, fields=fields, error=scrub_token(str(exc))[:300])

    channel.webhook_subscribed_at = utc_now()
    await session.flush()
    logger.info(
        "channel_webhook_subscribed",
        extra={"channel_id": channel_id, "fields": len(fields)},
    )
    return SubscribeResult(ok=True, fields=fields)


@router.get("/{channel_id}/secondary-receivers", response_model=list[SecondaryReceiver])
async def secondary_receivers(
    channel_id: int, session: SessionDep, _: RequireAdmin
) -> list[SecondaryReceiver]:
    """The apps that may take this Page's threads — where the real takeover app
    id comes from."""
    channel = await _meta_channel(session, channel_id)
    api, _config = await _api(session, channel)
    async with api:
        data = await api.secondary_receivers()
    return [
        SecondaryReceiver(id=str(item.get("id") or ""), name=str(item.get("name") or ""))
        for item in (data.get("data") or [])
        if isinstance(item, dict)
    ]
