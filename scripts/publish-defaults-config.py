"""Publish a new config version carrying the current code defaults.

Needed whenever a verification step lands a real number in `config/defaults.py`
after a config has already been published: the running system reads the DB, not
the module, so an unpublished default changes nothing.

Phase 02 used it twice — once for the verified embedding price ($0.20/1M, which
had been a deliberate 0đ placeholder) and once for the calibrated
`rag.min_similarity`.

    python scripts/publish-defaults-config.py

Goes through the normal draft -> publish path, so the change is versioned,
audited and rollback-able exactly like one made from the admin UI. Never edits a
published payload in place.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sqlalchemy import select  # noqa: E402

from src.auth.models import ROLE_ADMIN, AppUser  # noqa: E402
from src.config.defaults import build_default_config  # noqa: E402
from src.config.diff import diff_payloads  # noqa: E402
from src.config.models import STATUS_DRAFT, AgentConfigVersion  # noqa: E402
from src.config.publish_service import publish  # noqa: E402
from src.config.resolver import get_active_config  # noqa: E402
from src.config.service import next_version_no  # noqa: E402
from src.core.db import SessionFactory, engine  # noqa: E402
from src.core.logging import configure_logging  # noqa: E402

WORKSPACE_ID = 1


async def main() -> int:
    configure_logging()
    defaults = build_default_config()

    async with SessionFactory() as session:
        actor = (
            await session.execute(
                select(AppUser)
                .where(AppUser.role == ROLE_ADMIN, AppUser.is_active.is_(True))
                .order_by(AppUser.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        if actor is None:
            print("Chưa có admin nào — chạy `python -m scripts.seed` trước.")
            return 1

        current = await get_active_config(session, WORKSPACE_ID)
        changes = diff_payloads(current.model_dump(mode="json"), defaults.model_dump(mode="json"))
        if not changes:
            print("Config đang publish đã khớp với defaults — không có gì để publish.")
            return 0

        print(f"{len(changes)} thay đổi so với config đang chạy:")
        for change in changes:
            print(f"  {change['path']}: {change['old']!r} -> {change['new']!r}")

        draft = AgentConfigVersion(
            workspace_id=WORKSPACE_ID,
            version_no=await next_version_no(session, WORKSPACE_ID),
            status=STATUS_DRAFT,
            name="defaults sau bước verify",
            payload=defaults.model_dump(mode="json"),
            created_by=actor.id,
        )
        session.add(draft)
        await session.flush()

        published = await publish(session, version_id=draft.id, actor=actor)
        await session.commit()
        print(f"\nĐã publish version {published.version_no} (id={published.id}).")

    await engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
