"""认证存储使用的 PostgreSQL 短连接。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from threading import BoundedSemaphore
from urllib.parse import urlsplit

import asyncpg

_CONNECTION_LIMIT = 16
_CONNECT_TIMEOUT = 5.0
_COMMAND_TIMEOUT = 5.0
_CLOSE_TIMEOUT = 2.0
_DATABASE_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError)
_CONNECT_ERRORS = (*_DATABASE_ERRORS, ValueError)


class DatabaseUnavailable(RuntimeError):
    """数据库无法完成本次操作。"""


def normalize_database_url(database_url: str) -> str:
    """将项目使用的带驱动名称的 URL 转成 asyncpg 的 DSN。"""

    driver_prefix = "postgresql+asyncpg://"
    if database_url.startswith(driver_prefix):
        return "postgresql://" + database_url[len(driver_prefix) :]
    return database_url


class Database:
    def __init__(self, database_url: str) -> None:
        self._dsn = normalize_database_url(database_url)
        self._slots = BoundedSemaphore(_CONNECTION_LIMIT)

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[asyncpg.Connection]:
        try:
            url = urlsplit(self._dsn)
        except ValueError:
            raise DatabaseUnavailable("Database unavailable") from None
        if not self._dsn.startswith(("postgresql://", "postgres://")) or (
            not url.netloc and url.path in {"", "/"} and not url.query
        ):
            raise DatabaseUnavailable("Database unavailable")
        if not self._slots.acquire(blocking=False):
            raise DatabaseUnavailable("Database connection limit reached")
        try:
            try:
                connection = await asyncpg.connect(
                    self._dsn,
                    timeout=_CONNECT_TIMEOUT,
                    command_timeout=_COMMAND_TIMEOUT,
                )
            except _CONNECT_ERRORS:
                raise DatabaseUnavailable("Database unavailable") from None

            try:
                yield connection
            except _DATABASE_ERRORS:
                raise DatabaseUnavailable("Database unavailable") from None
            finally:
                try:
                    await connection.close(timeout=_CLOSE_TIMEOUT)
                except _DATABASE_ERRORS:
                    connection.terminate()
        finally:
            self._slots.release()
