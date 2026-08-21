"""Admin API for channels.

Setting credentials requires `admin`: a page access token is money-adjacent
(it can send messages as the shop), so it sits at the same trust level as the
protected config paths in C4.
"""

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select

from src.auth.dependencies import RequireAdmin, RequireEditor, SessionDep
from src.channels.models import Channel
from src.channels.schemas import (
    ChannelCreate,
    ChannelCredentialsIn,
    ChannelOut,
    ChannelPage,
    ChannelUpdate,
)
from src.config.resolver import get_config_or_default
from src.core.crypto import decrypt, encrypt, mask_secret
from src.core.errors import ConflictError, NotFoundError
from src.core.pagination import PageParams, apply_sort, page_params, paginate
from src.core.time_utils import utc_now

router = APIRouter(prefix="/api/admin/channels", tags=["channels"])

PageDep = Annotated[PageParams, Depends(page_params)]

DEFAULT_WORKSPACE_ID = 1


def _to_out(channel: Channel, warning_days: int = 0) -> ChannelOut:
    """Never leak the secret: report presence and a masked tail only."""
    out = ChannelOut.model_validate(channel)
    out.token_expiring_soon = _expiring_soon(channel.token_expires_at, warning_days)
    out.has_credentials = channel.credentials_encrypted is not None
    if out.has_credentials:
        try:
            out.credentials_hint = mask_secret(decrypt(channel.credentials_encrypted))
        except Exception:
            # A key ring that can no longer decrypt is an operational problem,
            # not a reason to fail the whole listing.
            out.credentials_hint = "(không giải mã được)"
    return out


def _expiring_soon(expires_at, warning_days: int) -> bool:
    """A page token that lapses silently is the likeliest way this integration
    dies in production, so the screen has to say so before it happens."""
    if expires_at is None or warning_days <= 0:
        return False
    return expires_at - utc_now() <= timedelta(days=warning_days)


async def _warning_days(session) -> int:
    config = await get_config_or_default(session, DEFAULT_WORKSPACE_ID)
    return config.channels.token_expiry_warning_days


async def _get_channel(session, channel_id: int) -> Channel:
    channel = await session.get(Channel, channel_id)
    if channel is None:
        raise NotFoundError("Không tìm thấy kênh")
    return channel


@router.get("", response_model=ChannelPage)
async def list_channels(session: SessionDep, params: PageDep, _: RequireEditor) -> ChannelPage:
    stmt = select(Channel).where(Channel.workspace_id == DEFAULT_WORKSPACE_ID)
    if params.q:
        stmt = stmt.where(Channel.name.ilike(f"%{params.q}%"))
    stmt = apply_sort(
        stmt, Channel, params.sort, allowed={"id", "name", "type", "created_at"}, default="id"
    )
    rows, total = await paginate(session, stmt, params)
    days = await _warning_days(session)
    return ChannelPage(
        items=[_to_out(r, days) for r in rows], total=total, page=params.page, size=params.size
    )


@router.get("/{channel_id}", response_model=ChannelOut)
async def read_channel(channel_id: int, session: SessionDep, _: RequireEditor) -> ChannelOut:
    return _to_out(await _get_channel(session, channel_id), await _warning_days(session))


@router.post("", response_model=ChannelOut, status_code=status.HTTP_201_CREATED)
async def create_channel(body: ChannelCreate, session: SessionDep, _: RequireAdmin) -> ChannelOut:
    existing = await session.execute(
        select(Channel).where(Channel.type == body.type, Channel.external_id == body.external_id)
    )
    if existing.scalar_one_or_none() is not None:
        raise ConflictError("Kênh với type + external_id này đã tồn tại")

    channel = Channel(workspace_id=DEFAULT_WORKSPACE_ID, **body.model_dump())
    session.add(channel)
    await session.flush()
    return _to_out(channel, await _warning_days(session))


@router.put("/{channel_id}", response_model=ChannelOut)
async def update_channel(
    channel_id: int, body: ChannelUpdate, session: SessionDep, _: RequireEditor
) -> ChannelOut:
    channel = await _get_channel(session, channel_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(channel, field, value)
    await session.flush()
    return _to_out(channel, await _warning_days(session))


@router.put("/{channel_id}/credentials", response_model=ChannelOut)
async def set_credentials(
    channel_id: int, body: ChannelCredentialsIn, session: SessionDep, _: RequireAdmin
) -> ChannelOut:
    channel = await _get_channel(session, channel_id)
    channel.credentials_encrypted, channel.key_version = encrypt(body.credentials)
    await session.flush()
    return _to_out(channel, await _warning_days(session))
