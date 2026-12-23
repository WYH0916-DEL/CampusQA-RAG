"""认证存储使用的 PostgreSQL 短连接与测试库安全护栏。"""

from __future__ import annotations

import asyncio
import inspect
import ipaddress
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from threading import BoundedSemaphore
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import asyncpg

_CONNECTION_LIMIT = 16
_CONNECT_TIMEOUT = 5.0
_COMMAND_TIMEOUT = 5.0
_CLOSE_TIMEOUT = 2.0
_DATABASE_ERRORS = (asyncpg.PostgresError, asyncpg.InterfaceError, OSError)
_CONNECT_ERRORS = (*_DATABASE_ERRORS, ValueError)
_TEST_DB_NAME_PATTERN = re.compile(r"^(?:test_[A-Za-z0-9_]+|[A-Za-z0-9_]+_test)$")
_PRODUCTION_DATABASE_ENV_NAMES: tuple[str, ...] = (
    "DATABASE_URL",
    "CAMPUSQA_MIGRATION_DATABASE_URL",
)
_REMOTE_ALLOWLIST_ENV_NAME = "CAMPUSQA_TEST_DB_ALLOWED_HOSTS"
_REQUIRE_DB_TESTS_ENV_NAME = "CAMPUSQA_REQUIRE_DB_TESTS"
_RUNTIME_TEST_ROLE = "campusqa_app"

# 四个测试库套件；每套的迁移/清理连接与业务运行连接必须指向同一个独立测试库。
TEST_DATABASE_SUITES: dict[str, tuple[str, str]] = {
    "user": ("A08_USER_DATABASE_URL", "A08_USER_RUNTIME_DATABASE_URL"),
    "ctr": ("A08_CTR_DATABASE_URL", "A08_CTR_RUNTIME_DATABASE_URL"),
    "migration": ("A08_MIG_DATABASE_URL", "A08_MIG_RUNTIME_DATABASE_URL"),
    "auth": ("CAMPUSQA_AUTH_TEST_DATABASE_URL", "CAMPUSQA_AUTH_TEST_APP_DATABASE_URL"),
}


class DatabaseUnavailable(RuntimeError):
    """数据库无法完成本次操作。"""


class TestDatabaseGuardError(RuntimeError):
    """测试库配置不满足隔离或连接身份护栏。"""

    __test__ = False


@dataclass(frozen=True, slots=True)
class TestDatabaseTarget:
    """解析后的连接目标；不保存口令等敏感信息。"""

    __test__ = False
    environment_name: str
    username: str
    host: str
    port: int
    database: str

    @property
    def identity(self) -> tuple[str, int, str]:
        """返回用于判断是否指向同一数据库的主机、端口与库名。"""
        return (self.host, self.port, self.database)


@dataclass(frozen=True, slots=True)
class TestDatabaseSuite:
    """一套已通过护栏核验的测试库迁移连接与业务运行连接。"""

    __test__ = False
    name: str
    target: TestDatabaseTarget
    migration_target: TestDatabaseTarget
    migration_url: str = field(repr=False)
    runtime_url: str = field(repr=False)


def normalize_database_url(database_url: str) -> str:
    """将项目使用的带驱动名称的 URL 转成 asyncpg 的 DSN。"""

    driver_prefix = "postgresql+asyncpg://"
    if database_url.startswith(driver_prefix):
        return "postgresql://" + database_url[len(driver_prefix) :]
    return database_url


def _parse_database_target(database_url: str, *, environment_name: str) -> TestDatabaseTarget:
    """只解析测试库 URL 的非敏感字段，错误信息不回显原始连接串。"""

    if not isinstance(database_url, str):
        raise TestDatabaseGuardError(f"{environment_name} 不是合法的 PostgreSQL URL")
    raw = database_url.strip()
    if not raw:
        raise TestDatabaseGuardError(f"{environment_name} 不是合法的 PostgreSQL URL")
    try:
        parts = urlsplit(raw)
        scheme = parts.scheme
        hostname = parts.hostname
        raw_port = parts.port
        raw_username = parts.username
        raw_path = parts.path
    except (ValueError, UnicodeError):
        raise TestDatabaseGuardError(f"{environment_name} 不是合法的 PostgreSQL URL") from None
    if scheme not in {"postgresql", "postgres", "postgresql+asyncpg"}:
        raise TestDatabaseGuardError(f"{environment_name} 必须是 PostgreSQL 连接 URL")
    host = (hostname or "").rstrip(".").lower()
    username = unquote(raw_username or "")
    database = unquote(raw_path[1:] if raw_path.startswith("/") else raw_path)
    port = raw_port or 5432
    if not host or not database or not username:
        raise TestDatabaseGuardError(f"{environment_name} 缺少主机、库名或用户名")
    if not 1 <= port <= 65535:
        raise TestDatabaseGuardError(f"{environment_name} 的端口超出合法范围")
    return TestDatabaseTarget(environment_name, username, host, port, database)


def _is_loopback_host(host: str) -> bool:
    """判断主机是否为本机回环地址或 localhost。"""

    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _allowed_remote_targets(environ: Mapping[str, str]) -> tuple[set[str], set[str]]:
    """解析远程测试主机白名单；任何含通配符的配置都直接拒绝。"""

    raw = environ.get(_REMOTE_ALLOWLIST_ENV_NAME, "")
    if "*" in raw:
        raise TestDatabaseGuardError(
            f"{_REMOTE_ALLOWLIST_ENV_NAME} 禁止通配符 '*'，必须逐项列明受信测试主机"
        )
    allowed_hosts: set[str] = set()
    allowed_host_ports: set[str] = set()
    for item in raw.split(","):
        entry = item.strip().lower()
        if not entry:
            continue
        host = entry
        port: int | None = None
        if entry.startswith("["):
            end = entry.find("]")
            if end == -1:
                raise TestDatabaseGuardError(f"{_REMOTE_ALLOWLIST_ENV_NAME} 含有非法主机项")
            host = entry[1:end]
            remainder = entry[end + 1 :]
            if remainder:
                if not remainder.startswith(":") or not remainder[1:].isdigit():
                    raise TestDatabaseGuardError(f"{_REMOTE_ALLOWLIST_ENV_NAME} 含有非法主机项")
                port = int(remainder[1:])
        elif entry.count(":") == 1:
            host, raw_port = entry.rsplit(":", 1)
            if not raw_port.isdigit():
                raise TestDatabaseGuardError(f"{_REMOTE_ALLOWLIST_ENV_NAME} 含有非法主机项")
            port = int(raw_port)
        host = host.strip().rstrip(".")
        if not host:
            raise TestDatabaseGuardError(f"{_REMOTE_ALLOWLIST_ENV_NAME} 含有非法主机项")
        if port is not None and not 1 <= port <= 65535:
            raise TestDatabaseGuardError(f"{_REMOTE_ALLOWLIST_ENV_NAME} 含有非法主机项")
        if port is None:
            allowed_hosts.add(host)
        else:
            allowed_host_ports.add(f"{host}:{port}")
    return allowed_hosts, allowed_host_ports


def validate_test_database_url(
    database_url: str,
    *,
    environment_name: str = "test database URL",
    environ: Mapping[str, str] | None = None,
) -> TestDatabaseTarget:
    """纯校验测试库 URL：命名、本机/白名单、与生产目标冲突；不建立连接。"""

    env = os.environ if environ is None else environ
    target = _parse_database_target(database_url, environment_name=environment_name)
    if not _TEST_DB_NAME_PATTERN.fullmatch(target.database):
        raise TestDatabaseGuardError(
            f"{environment_name} 的库名必须匹配 test_ 前缀或 _test 后缀，实际为 {target.database}"
        )
    allowed_hosts, allowed_host_ports = _allowed_remote_targets(env)
    if not _is_loopback_host(target.host):
        host_port = f"{target.host}:{target.port}"
        if target.host not in allowed_hosts and host_port not in allowed_host_ports:
            raise TestDatabaseGuardError(
                f"{environment_name} 使用非本机主机 {target.host}，未在 "
                f"{_REMOTE_ALLOWLIST_ENV_NAME} 显式白名单中登记"
            )
    for production_name in _PRODUCTION_DATABASE_ENV_NAMES:
        production_url = env.get(production_name, "")
        if not isinstance(production_url, str):
            raise TestDatabaseGuardError(f"{production_name} 不是合法的 PostgreSQL URL")
        production_url = production_url.strip()
        if not production_url:
            continue
        production = _parse_database_target(production_url, environment_name=production_name)
        if production.identity == target.identity:
            raise TestDatabaseGuardError(
                f"{environment_name} 与生产目标 {production_name} 指向同一数据库"
            )
    return target


def is_db_tests_required(environ: Mapping[str, str] | None = None) -> bool:
    """CAMPUSQA_REQUIRE_DB_TESTS=1 时，缺少测试库或用例跳过直接失败。"""

    env = os.environ if environ is None else environ
    value = env.get(_REQUIRE_DB_TESTS_ENV_NAME, "")
    return isinstance(value, str) and value.strip() == "1"


def missing_test_database_environments(
    suite: str, *, environ: Mapping[str, str] | None = None
) -> tuple[str, ...]:
    """返回某套测试库缺失的环境变量名，供夹具决定跳过还是按 REQUIRE 失败。"""

    if suite not in TEST_DATABASE_SUITES:
        raise TestDatabaseGuardError(f"未知测试库套件：{suite}")
    env = os.environ if environ is None else environ
    missing: list[str] = []
    for name in TEST_DATABASE_SUITES[suite]:
        value = env.get(name, "")
        if not isinstance(value, str) or not value.strip():
            missing.append(name)
    return tuple(missing)


def load_test_database_suite(
    suite: str, *, environ: Mapping[str, str] | None = None
) -> TestDatabaseSuite:
    """读取并核验一套测试库连接；配置不完整或不隔离时抛出 TestDatabaseGuardError。"""

    if suite not in TEST_DATABASE_SUITES:
        raise TestDatabaseGuardError(f"未知测试库套件：{suite}")
    env = os.environ if environ is None else environ
    migration_env, runtime_env = TEST_DATABASE_SUITES[suite]
    if missing_test_database_environments(suite, environ=env):
        raise TestDatabaseGuardError(
            f"缺少 {migration_env} 或 {runtime_env}，需要隔离测试库的迁移/清理连接与运行连接"
        )
    migration_url = env[migration_env].strip()
    runtime_url = env[runtime_env].strip()

    configured: list[tuple[str, TestDatabaseTarget]] = []
    for suite_name, names in TEST_DATABASE_SUITES.items():
        for name in names:
            raw = env.get(name, "")
            if raw is None:
                continue
            if not isinstance(raw, str):
                raise TestDatabaseGuardError(f"{name} 不是合法的 PostgreSQL URL")
            if not raw.strip():
                continue
            target = validate_test_database_url(raw.strip(), environment_name=name, environ=env)
            configured.append((suite_name, target))
    for index, (left_suite, left_target) in enumerate(configured):
        for right_suite, right_target in configured[index + 1 :]:
            if left_suite == right_suite:
                continue
            if left_target.database == right_target.database:
                raise TestDatabaseGuardError(
                    f"多套测试库 DSN 不得复用同一数据库名 {left_target.database}："
                    f"{left_suite} 与 {right_suite}"
                )

    source_target = validate_test_database_url(
        migration_url, environment_name=migration_env, environ=env
    )
    runtime_target = validate_test_database_url(
        runtime_url, environment_name=runtime_env, environ=env
    )
    if source_target.identity != runtime_target.identity:
        raise TestDatabaseGuardError(
            f"{migration_env} 与 {runtime_env} 必须指向同一测试库（仅账号可不同）"
        )
    if source_target.username == _RUNTIME_TEST_ROLE:
        raise TestDatabaseGuardError(f"{migration_env} 不得使用业务运行角色 campusqa_app")
    if runtime_target.username != _RUNTIME_TEST_ROLE:
        raise TestDatabaseGuardError(f"{runtime_env} 必须使用业务运行角色 campusqa_app")
    return TestDatabaseSuite(
        name=suite,
        target=runtime_target,
        migration_target=source_target,
        migration_url=migration_url,
        runtime_url=runtime_url,
    )


def ensure_current_database_matches(actual: object, target: TestDatabaseTarget) -> None:
    """连接建立后核对 current_database()，防止 DSN 被替换或搜索路径误连。"""

    if actual != target.database:
        raise TestDatabaseGuardError(
            f"实际连接的数据库 {actual!s} 与已验证测试库 {target.database} 不一致"
        )


def ensure_current_user_matches(actual: object, expected_user: str) -> None:
    """连接建立后核对 current_user，防止测试夹具使用错误账号。"""

    if actual != expected_user:
        raise TestDatabaseGuardError(
            f"连接账号 {actual!s} 与已验证的测试库角色 {expected_user} 不一致"
        )


async def _verify_connection_identity(
    connection: Any, *, target: TestDatabaseTarget, expected_username: str
) -> None:
    """在连接上读取实际库名与账号并逐一核对。"""

    actual_database = await connection.fetchval("SELECT current_database()")
    ensure_current_database_matches(actual_database, target)
    actual_user = await connection.fetchval("SELECT current_user")
    ensure_current_user_matches(actual_user, expected_username)


async def _close_connection_quietly(connection: Any) -> None:
    """尽力关闭失败连接，且不覆盖原始护栏异常。"""

    close = getattr(connection, "close", None)
    if close is None:
        return
    try:
        result = close()
    except Exception:
        return
    if inspect.isawaitable(result):
        try:
            await asyncio.wait_for(result, timeout=_CLOSE_TIMEOUT)
        except (Exception, asyncio.CancelledError):
            pass


async def connect_test_database(
    suite: str,
    *,
    role: Literal["migration", "runtime"],
    environ: Mapping[str, str] | None = None,
    connection_factory: Callable[..., Awaitable[Any]] = asyncpg.connect,
    timeout: float = _CONNECT_TIMEOUT,
    command_timeout: float = _COMMAND_TIMEOUT,
) -> tuple[Any, TestDatabaseSuite]:
    """先完成全套护栏校验再连接，并在执行任何 SQL 前核对当前库名与账号。"""

    if role not in {"migration", "runtime"}:
        raise TestDatabaseGuardError("测试库连接角色必须是 migration 或 runtime")
    config = load_test_database_suite(suite, environ=environ)
    if role == "migration":
        target = config.migration_target
        database_url = config.migration_url
        expected_username = config.migration_target.username
        if expected_username == _RUNTIME_TEST_ROLE:
            raise TestDatabaseGuardError("迁移/清理连接不得使用业务运行角色 campusqa_app")
    else:
        target = config.target
        database_url = config.runtime_url
        expected_username = _RUNTIME_TEST_ROLE
    connection = await connection_factory(
        normalize_database_url(database_url), timeout=timeout, command_timeout=command_timeout
    )
    try:
        await _verify_connection_identity(
            connection, target=target, expected_username=expected_username
        )
        return connection, config
    except BaseException:
        await _close_connection_quietly(connection)
        raise


def verify_current_database_sync(
    database_url: str,
    *,
    environment_name: str = "test database URL",
    environ: Mapping[str, str] | None = None,
) -> TestDatabaseTarget:
    """同步入口：先纯校验，再在 Alembic 等破坏性命令前核对实际库名与账号。"""

    env = os.environ if environ is None else environ
    target = validate_test_database_url(
        database_url, environment_name=environment_name, environ=env
    )

    async def _verify() -> None:
        connection = await asyncpg.connect(
            normalize_database_url(database_url), timeout=_CONNECT_TIMEOUT
        )
        try:
            await _verify_connection_identity(
                connection, target=target, expected_username=target.username
            )
        finally:
            await _close_connection_quietly(connection)

    asyncio.run(_verify())
    return target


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
