"""Create or update an admin/editor account from the command line.

    python -m scripts.create_admin --email a@b.vn --password '...' --role admin

Passwords are read from the argument or, preferably, from stdin so they do not
land in shell history. Existing accounts have their password and role updated
and all their sessions revoked, which is what "reset this account" should mean.
"""

import argparse
import asyncio
import getpass
import logging
import sys

from sqlalchemy import select

from src.app.settings import get_settings
from src.auth.models import ROLES, AppUser
from src.auth.service import revoke_all_for_user
from src.core.db import SessionFactory, engine
from src.core.logging import configure_logging
from src.core.password import hash_password

logger = logging.getLogger("create_admin")

WORKSPACE_ID = 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create or update an admin user")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", help="omit to be prompted (recommended)")
    parser.add_argument("--role", default="admin", choices=list(ROLES))
    parser.add_argument("--full-name", default=None)
    return parser.parse_args(argv)


async def upsert_user(email: str, password: str, role: str, full_name: str | None) -> str:
    async with SessionFactory() as session:
        stmt = select(AppUser).where(AppUser.email == email)
        user = (await session.execute(stmt)).scalar_one_or_none()

        if user is None:
            session.add(
                AppUser(
                    workspace_id=WORKSPACE_ID,
                    email=email,
                    password_hash=hash_password(password),
                    full_name=full_name,
                    role=role,
                )
            )
            action = "created"
        else:
            user.password_hash = hash_password(password)
            user.role = role
            user.is_active = True
            if full_name:
                user.full_name = full_name
            # A password reset must not leave old sessions alive.
            await revoke_all_for_user(session, user.id)
            action = "updated"

        await session.commit()
    return action


async def main(argv: list[str]) -> int:
    args = parse_args(argv)
    configure_logging(get_settings().log_level)

    password = args.password or getpass.getpass("Mật khẩu: ")
    if len(password) < 8:
        print("Mật khẩu phải từ 8 ký tự trở lên", file=sys.stderr)
        return 2

    try:
        action = await upsert_user(args.email.lower().strip(), password, args.role, args.full_name)
    finally:
        await engine.dispose()

    print(f"User {args.email} {action} (role={args.role})")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
