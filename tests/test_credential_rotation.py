"""Encryption key rotation (H7) and the write-only credential boundary."""

import os

from cryptography.fernet import Fernet
from sqlalchemy import select

from src.channels.credential_rotation import rotate_channel_credentials
from src.channels.models import CHANNEL_MESSENGER, Channel
from src.core.crypto import current_key_version, decrypt
from tests.conftest import login


def _oldest_key() -> str:
    """Last entry of the ring — the ring is ordered newest first."""
    return os.environ["APP_ENCRYPTION_KEYS"].split(",")[-1]


async def test_rotation_reencrypts_stale_rows(session, seeded):
    # A row written under the previous key, as it would exist after adding a new one.
    legacy_blob = Fernet(_oldest_key().encode()).encrypt(b"old-page-token")
    channel = Channel(
        workspace_id=1,
        type=CHANNEL_MESSENGER,
        name="Legacy page",
        external_id="page-legacy",
        credentials_encrypted=legacy_blob,
        key_version=1,
    )
    session.add(channel)
    await session.commit()

    summary = await rotate_channel_credentials(session)
    await session.commit()

    assert summary == {"examined": 1, "rotated": 1, "failed": 0}

    refreshed = (
        await session.execute(select(Channel).where(Channel.id == channel.id))
    ).scalar_one()
    assert refreshed.key_version == current_key_version()
    assert refreshed.credentials_encrypted != legacy_blob
    assert decrypt(refreshed.credentials_encrypted) == "old-page-token"


async def test_rotation_is_a_no_op_when_everything_is_current(session, seeded):
    summary = await rotate_channel_credentials(session)
    assert summary == {"examined": 0, "rotated": 0, "failed": 0}


async def test_credentials_are_never_returned_in_full(client, seeded):
    await login(client)
    created = await client.post(
        "/api/admin/channels",
        json={"type": "messenger", "name": "Page", "external_id": "page-2"},
    )
    channel_id = created.json()["id"]

    response = await client.put(
        f"/api/admin/channels/{channel_id}/credentials",
        json={"credentials": "EAAG-super-secret-token"},
    )
    body = response.json()

    assert response.status_code == 200
    assert body["has_credentials"] is True
    assert "EAAG-super-secret-token" not in response.text
    assert body["credentials_hint"].endswith("oken")
    assert body["credentials_hint"].startswith("•")
