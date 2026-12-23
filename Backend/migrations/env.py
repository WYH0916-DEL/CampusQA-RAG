"""使用专用部署 DSN 运行共享的 PostgreSQL 迁移链。"""

import asyncio
import os
from configparser import InterpolationError
from functools import partial
from logging.config import fileConfig

import asyncpg
from alembic import context
from campusqa_platform.db import normalize_database_url
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

_SEARCH_PATH_SQL = "SET LOCAL search_path TO public, pg_temp"
_MIGRATION_LOCK_SQL = (
    "SELECT pg_catalog.pg_advisory_xact_lock("
    "pg_catalog.hashtext('campusqa'), pg_catalog.hashtext('alembic'))"
)


def migrate(connection: Connection) -> None:
    if connection.exec_driver_sql(
        "SELECT current_user = 'campusqa_app' OR session_user = 'campusqa_app'"
    ).scalar():
        raise RuntimeError("Alembic 迁移须使用部署角色，不能使用 campusqa_app。")
    connection.exec_driver_sql(_SEARCH_PATH_SQL)
    connection.exec_driver_sql(_MIGRATION_LOCK_SQL)
    context.configure(connection=connection, version_table_schema="public")
    context.run_migrations()


async def connect(database_url: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(database_url)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, ValueError) as error:
        raise RuntimeError(f"无法连接迁移数据库（{type(error).__name__}）。") from None


async def run_online() -> None:
    database_url = (
        os.getenv("CAMPUSQA_MIGRATION_DATABASE_URL", "").strip()
        or os.getenv("DATABASE_URL", "").strip()
    )
    if not database_url:
        try:
            database_url = config.get_main_option("sqlalchemy.url", "")
        except InterpolationError:
            raise RuntimeError(
                "请通过 CAMPUSQA_MIGRATION_DATABASE_URL 设置迁移数据库连接地址。"
            ) from None
    dsn = normalize_database_url(database_url)
    if not dsn.startswith(("postgresql://", "postgres://")):
        raise RuntimeError("请将 CAMPUSQA_MIGRATION_DATABASE_URL 设置为 PostgreSQL 连接地址。")

    engine = create_async_engine(
        "postgresql+asyncpg://",
        async_creator=partial(connect, dsn),
        isolation_level="READ COMMITTED",
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


def run_offline() -> None:
    context.configure(
        dialect_name="postgresql",
        dialect_opts={"paramstyle": "named"},
        literal_binds=True,
        version_table_schema="public",
    )
    with context.begin_transaction():
        context.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        context.execute(_SEARCH_PATH_SQL)
        context.execute(_MIGRATION_LOCK_SQL)
        context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    asyncio.run(run_online())
