"""Insert the G1 demo accounts and lookup entries by business key."""

import argparse
import asyncio
import os
import sys

import asyncpg

from campusqa_platform.db import normalize_database_url
from campusqa_platform.passwords import hash_password

MIGRATION_URL_ENV = "CAMPUSQA_MIGRATION_DATABASE_URL"
ACCOUNTS = (
    ("demo01", "user", "undergraduate", "青禾", "CAMPUSQA_SEED_DEMO01_PASSWORD"),
    ("demo02", "user", "graduate", "知远", "CAMPUSQA_SEED_DEMO02_PASSWORD"),
    ("admin", "admin", "unset", "演示管理员", "CAMPUSQA_SEED_ADMIN_PASSWORD"),
)
DEPARTMENTS = ("教务部（招生办公室）", "学生工作部", "总务后勤部", "图书馆")
TOPICS = ("教务", "学工", "后勤", "图书", "就业", "其他")


async def _seed(database_url: str, passwords: tuple[str, ...]) -> None:
    dsn = normalize_database_url(database_url)
    if not dsn.startswith(("postgresql://", "postgres://")):
        raise ValueError("Expected a PostgreSQL connection URL")
    accounts = [
        (username, hash_password(password), role, identity, nickname)
        for (username, role, identity, nickname, _), password in zip(
            ACCOUNTS, passwords, strict=True
        )
    ]
    connection = await asyncpg.connect(dsn, timeout=10)
    try:
        async with connection.transaction(isolation="read_committed"):
            if await connection.fetchval(
                "SELECT current_user = 'campusqa_app' OR session_user = 'campusqa_app'"
            ):
                raise PermissionError("The runtime account cannot initialize the database")
            await connection.execute(
                "SELECT pg_catalog.pg_advisory_xact_lock("
                "pg_catalog.hashtext('campusqa'), pg_catalog.hashtext('alembic'))"
            )
            await connection.executemany(
                """
                INSERT INTO public.users (username, password_hash, role, identity_type, nickname)
                SELECT $1::text, $2::text, $3::text, $4::text, $5::text
                WHERE NOT EXISTS (
                    SELECT 1 FROM public.users WHERE lower(username) = lower($1::text)
                )
                ON CONFLICT (lower(username)) DO NOTHING
                """,
                accounts,
            )
            await connection.executemany(
                """
                INSERT INTO public.departments (name, sort_order)
                SELECT $1::text, $2::integer
                WHERE NOT EXISTS (SELECT 1 FROM public.departments WHERE name = $1::text)
                ON CONFLICT (name) DO NOTHING
                """,
                ((name, position) for position, name in enumerate(DEPARTMENTS, start=1)),
            )
            await connection.executemany(
                """
                INSERT INTO public.topics (name, sort_order)
                SELECT $1::text, $2::integer
                WHERE NOT EXISTS (SELECT 1 FROM public.topics WHERE name = $1::text)
                ON CONFLICT (name) DO NOTHING
                """,
                ((name, position) for position, name in enumerate(TOPICS, start=1)),
            )
    finally:
        await connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    password_env = tuple(account[4] for account in ACCOUNTS)
    required_env = (MIGRATION_URL_ENV, *password_env)
    missing = [name for name in required_env if not os.getenv(name, "").strip()]
    if missing:
        parser.error(f"Set these environment variables: {', '.join(missing)}")

    passwords = tuple(os.environ[name] for name in password_env)
    if len(set(passwords)) != len(ACCOUNTS):
        parser.error("Set a distinct password for each demo account.")

    try:
        asyncio.run(_seed(os.environ[MIGRATION_URL_ENV].strip(), passwords))
    except asyncpg.UndefinedTableError:
        print("Apply the Alembic migrations before running campusqa-seed.", file=sys.stderr)
        return 1
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError) as error:
        print(f"CampusQA database initialization failed ({type(error).__name__}).", file=sys.stderr)
        return 1
    print("CampusQA demo accounts and lookup entries are initialized.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
