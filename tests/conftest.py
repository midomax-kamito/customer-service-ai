"""Test harness.

Design choices worth knowing:

* The environment is rewritten BEFORE any `src` import so the whole process —
  app engine included — points at a dedicated `*_test` database. Nothing here can
  touch the development database.
* Schema comes from `alembic upgrade head`, not `create_all`, so the migration is
  what the suite actually exercises.
* Redis is faked in-process, so the suite needs no network.
"""

import asyncio
import base64
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]

_dev_url = os.environ.get("DATABASE_URL") or "postgresql+asyncpg://csai:csai@localhost:5433/csai"
_base_url, _, _dev_db = _dev_url.rpartition("/")
TEST_DB_NAME = f"{_dev_db}_test"
TEST_DATABASE_URL = f"{_base_url}/{TEST_DB_NAME}"

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["ENVIRONMENT"] = "test"
os.environ["LOG_LEVEL"] = "WARNING"
# Deterministic two-key ring so rotation can be exercised without touching .env.
os.environ["APP_ENCRYPTION_KEYS"] = ",".join(
    base64.urlsafe_b64encode(bytes([i] * 32)).decode() for i in (7, 3)
)

import fakeredis.aioredis  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from src.app.main import app  # noqa: E402
from src.auth.models import ROLE_ADMIN, ROLE_EDITOR, AppUser  # noqa: E402
from src.channels.models import CHANNEL_WEB, Channel, Workspace  # noqa: E402
from src.config.defaults import build_default_config  # noqa: E402
from src.config.models import STATUS_PUBLISHED, AgentConfigVersion  # noqa: E402
from src.core import rate_limit  # noqa: E402
from src.core.db import SessionFactory, engine  # noqa: E402
from src.core.password import hash_password  # noqa: E402
from src.core.redis_client import set_redis  # noqa: E402
from src.core.time_utils import utc_now  # noqa: E402

ADMIN_EMAIL = "admin@shop.vn"
EDITOR_EMAIL = "editor@shop.vn"
PASSWORD = "test-password-123"


async def _ensure_test_database() -> None:
    """Create the test database if it does not exist yet."""
    import asyncpg

    admin_dsn = _base_url.replace("postgresql+asyncpg://", "postgresql://") + "/postgres"
    conn = await asyncpg.connect(admin_dsn)
    try:
        exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", TEST_DB_NAME)
        if not exists:
            await conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> None:
    asyncio.run(_ensure_test_database())
    # Subprocess because migrations/env.py owns its own event loop.
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env={**os.environ, "DATABASE_URL": TEST_DATABASE_URL},
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed:\n{result.stdout}\n{result.stderr}")


@pytest.fixture(autouse=True)
async def clean_database(migrated_database) -> None:
    """Empty every table before each test so cases cannot leak into each other."""
    async with engine.begin() as conn:
        tables = (
            (
                await conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema='public' AND table_name <> 'alembic_version'"
                    )
                )
            )
            .scalars()
            .all()
        )
        if tables:
            joined = ", ".join(f'"{t}"' for t in tables)
            await conn.execute(text(f"TRUNCATE {joined} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def fake_redis():
    """In-process Redis. A fresh instance per test also resets rate-limit counters."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    set_redis(client)
    rate_limit.reset_fallback()
    yield client
    set_redis(None)


@pytest.fixture
def frozen_rate_limit_window(monkeypatch):
    """Pin the fixed-window bucket for tests that count their way to a 429.

    `check_limit` buckets by `int(time.time()) // window_seconds`. A test that
    fires N requests expecting the (N-1)th to trip has no 429 at all when the
    minute boundary lands mid-loop: the hits split across two counters and
    neither reaches the limit. That is a real, ~1-in-50 red build, and it gets
    likelier the slower the box — exactly the wrong property for a CI gate that
    blocks merges. Freezing the clock the limiter reads removes the boundary
    without weakening what the test asserts.

    `monotonic` is passed through untouched: `_fallback_allows` uses it for the
    Redis-down path, which is a sliding window and does not have this problem.
    """
    frozen = time.time()
    monkeypatch.setattr(
        rate_limit, "time", SimpleNamespace(time=lambda: frozen, monotonic=time.monotonic)
    )
    return frozen


@pytest.fixture
async def session():
    async with SessionFactory() as db_session:
        yield db_session
        await db_session.commit()


@pytest.fixture
async def seeded(session) -> dict:
    """Workspace, web channel, an admin, an editor and a published config v1."""
    workspace = Workspace(id=1, name="Test shop")
    session.add(workspace)

    channel = Channel(workspace_id=1, type=CHANNEL_WEB, name="Web widget")
    session.add(channel)

    admin = AppUser(
        workspace_id=1,
        email=ADMIN_EMAIL,
        password_hash=hash_password(PASSWORD),
        full_name="Admin",
        role=ROLE_ADMIN,
    )
    editor = AppUser(
        workspace_id=1,
        email=EDITOR_EMAIL,
        password_hash=hash_password(PASSWORD),
        full_name="Editor",
        role=ROLE_EDITOR,
    )
    session.add_all([admin, editor])
    await session.flush()

    version = AgentConfigVersion(
        workspace_id=1,
        version_no=1,
        status=STATUS_PUBLISHED,
        name="v1",
        payload=build_default_config().model_dump(mode="json"),
        created_by=admin.id,
        published_at=utc_now(),
        published_by=admin.id,
    )
    session.add(version)
    await session.commit()

    return {
        "workspace": workspace,
        "channel": channel,
        "admin": admin,
        "editor": editor,
        "version": version,
    }


@pytest.fixture
async def fake_published_config(session, seeded, fake_redis):
    """Republish the seeded config with the scripted model (and any overrides).

    The published payload is what a request-path test resolves, so switching the
    model has to happen THERE rather than in a local `AgentConfig` object. The
    Redis key is dropped so the next read does not serve the previous payload.
    """
    from src.config.models import STATUS_PUBLISHED, AgentConfigVersion
    from src.config.resolver import cache_key
    from src.core.redis_client import get_redis
    from tests.factories import build_config

    async def _publish(**overrides):
        version = await session.scalar(
            select(AgentConfigVersion).where(AgentConfigVersion.status == STATUS_PUBLISHED)
        )
        version.payload = build_config(**overrides).model_dump(mode="json")
        await session.commit()
        await get_redis().delete(cache_key(1))
        return version

    return _publish


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as async_client:
        yield async_client


async def login(client: AsyncClient, email: str = ADMIN_EMAIL) -> None:
    """Log the shared client in; the session cookie is kept by the client jar."""
    response = await client.post(
        "/api/admin/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
