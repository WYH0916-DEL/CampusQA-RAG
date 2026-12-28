"""认证/业务仓储共用的 PostgreSQL 连接池与测试库安全护栏。"""

from __future__ import annotations

import asyncio
import inspect
import ipaddress
import os
import re
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

import asyncpg

# 进程内每个事件循环、每个 DSN 只有一个 asyncpg 池；等待获取使用有界超时，不再立即拒绝。
DEFAULT_DB_POOL_MIN_SIZE = 2
DEFAULT_DB_POOL_MAX_SIZE = 20
DEFAULT_DB_POOL_ACQUIRE_TIMEOUT = 5.0
DEFAULT_DB_POOL_CONNECT_TIMEOUT = 5.0
DEFAULT_DB_POOL_COMMAND_TIMEOUT = 10.0
DEFAULT_DB_POOL_MAX_INACTIVE_SECONDS = 300.0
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


@dataclass(frozen=True, slots=True)
class DatabasePoolConfig:
    """进程级 asyncpg 连接池配置；同一 DSN 下 Database 与 chat 共用池。"""

    min_size: int = DEFAULT_DB_POOL_MIN_SIZE
    max_size: int = DEFAULT_DB_POOL_MAX_SIZE
    acquire_timeout: float = DEFAULT_DB_POOL_ACQUIRE_TIMEOUT
    connect_timeout: float = DEFAULT_DB_POOL_CONNECT_TIMEOUT
    command_timeout: float = DEFAULT_DB_POOL_COMMAND_TIMEOUT
    max_inactive_connection_lifetime: float = DEFAULT_DB_POOL_MAX_INACTIVE_SECONDS

    def __post_init__(self) -> None:
        if self.min_size < 0 or self.max_size < 1 or self.min_size > self.max_size:
            raise ValueError("数据库连接池大小配置非法")
        for name in (
            "acquire_timeout",
            "connect_timeout",
            "command_timeout",
            "max_inactive_connection_lifetime",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"数据库连接池 {name} 必须大于 0")


def pool_config_from_settings(settings: Any) -> DatabasePoolConfig:
    """从两端 Settings 读取池参数；缺失字段时回退平台默认值。"""

    return DatabasePoolConfig(
        min_size=int(getattr(settings, "db_pool_min_size", DEFAULT_DB_POOL_MIN_SIZE)),
        max_size=int(getattr(settings, "db_pool_max_size", DEFAULT_DB_POOL_MAX_SIZE)),
        acquire_timeout=float(
            getattr(settings, "db_pool_acquire_timeout_seconds", DEFAULT_DB_POOL_ACQUIRE_TIMEOUT)
        ),
        connect_timeout=float(
            getattr(settings, "db_pool_connect_timeout_seconds", DEFAULT_DB_POOL_CONNECT_TIMEOUT)
        ),
        command_timeout=float(
            getattr(settings, "db_pool_command_timeout_seconds", DEFAULT_DB_POOL_COMMAND_TIMEOUT)
        ),
        max_inactive_connection_lifetime=float(
            getattr(settings, "db_pool_max_inactive_seconds", DEFAULT_DB_POOL_MAX_INACTIVE_SECONDS)
        ),
    )


_configured_pool_config = DatabasePoolConfig()


def configure_database_pool(config: DatabasePoolConfig) -> None:
    """由 FastAPI 应用启动时配置默认池参数；不主动断开旧池。"""

    global _configured_pool_config
    _configured_pool_config = config


def get_database_pool_config() -> DatabasePoolConfig:
    return _configured_pool_config


class _LoopPoolRegistry:
    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop_ref: weakref.ReferenceType[asyncio.AbstractEventLoop] = weakref.ref(loop)
        self.pools: dict[tuple[str, DatabasePoolConfig], asyncpg.Pool] = {}
        self.initializing: dict[tuple[str, DatabasePoolConfig], asyncio.Task[asyncpg.Pool]] = {}
        self.lock = asyncio.Lock()


_POOL_REGISTRIES: dict[int, _LoopPoolRegistry] = {}


def _prune_closed_pool_registries() -> None:
    for key, registry in list(_POOL_REGISTRIES.items()):
        loop = registry.loop_ref()
        if loop is not None and not loop.is_closed():
            continue
        for pool in registry.pools.values():
            try:
                pool.terminate()
            except Exception:
                pass
        for task in registry.initializing.values():
            try:
                task.cancel()
            except Exception:
                pass
        registry.initializing.clear()
        registry.pools.clear()
        _POOL_REGISTRIES.pop(key, None)


def _registry_for_current_loop() -> _LoopPoolRegistry:
    _prune_closed_pool_registries()
    loop = asyncio.get_running_loop()
    key = id(loop)
    registry = _POOL_REGISTRIES.get(key)
    if registry is None or registry.loop_ref() is not loop:
        registry = _LoopPoolRegistry(loop)
        _POOL_REGISTRIES[key] = registry
    return registry


def _consume_init_task_result(task: asyncio.Task[asyncpg.Pool]) -> None:
    """任务可能已无等待者（调用方超时/取消），消费结果避免未检索异常告警。"""

    if task.cancelled():
        return
    try:
        task.exception()
    except BaseException:
        pass


async def _create_shared_pool(
    registry: _LoopPoolRegistry,
    key: tuple[str, DatabasePoolConfig],
    dsn: str,
    cfg: DatabasePoolConfig,
) -> asyncpg.Pool:
    current = asyncio.current_task()
    pool: asyncpg.Pool | None = None
    registered = False
    try:
        pool = await asyncpg.create_pool(
            dsn,
            min_size=cfg.min_size,
            max_size=cfg.max_size,
            max_inactive_connection_lifetime=cfg.max_inactive_connection_lifetime,
            timeout=cfg.connect_timeout,
            command_timeout=cfg.command_timeout,
        )
        async with registry.lock:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            keep = (
                loop is not None
                and _POOL_REGISTRIES.get(id(loop)) is registry
                and not loop.is_closed()
            )
            if keep:
                previous = registry.pools.get(key)
                if previous is not None and previous is not pool:
                    try:
                        previous.terminate()
                    except Exception:
                        pass
                registry.pools[key] = pool
                registered = True
        return pool
    finally:
        if current is not None and registry.initializing.get(key) is current:
            registry.initializing.pop(key, None)
        if pool is not None and not registered:
            try:
                pool.terminate()
            except Exception:
                pass


async def get_shared_pool(
    dsn: str,
    *,
    config: DatabasePoolConfig | None = None,
    wait_timeout: float | None = None,
) -> asyncpg.Pool:
    """获取当前事件循环内按 DSN+配置共享的池。

    同一 key 的并发冷启动共享一个创建任务；调用方只在注册/查找时持锁，等待
    创建任务在 ``wait_timeout``（默认 connect_timeout）内完成，超时或取消只
    结束调用方等待而不取消共享任务；失败记录在任务结束时清除以便下一次恢复。
    """

    cfg = config or _configured_pool_config
    registry = _registry_for_current_loop()
    key = (dsn, cfg)
    existing = registry.pools.get(key)
    if existing is not None and not existing.is_closing():
        return existing
    task: asyncio.Task[asyncpg.Pool] | None = None
    async with registry.lock:
        existing = registry.pools.get(key)
        if existing is not None and not existing.is_closing():
            return existing
        if existing is not None and existing.is_closing():
            registry.pools.pop(key, None)
            try:
                existing.terminate()
            except Exception:
                pass
        task = registry.initializing.get(key)
        if task is not None and task.done():
            registry.initializing.pop(key, None)
            task = None
        if task is None:
            task = asyncio.create_task(_create_shared_pool(registry, key, dsn, cfg))
            registry.initializing[key] = task
            task.add_done_callback(_consume_init_task_result)
    timeout = cfg.connect_timeout if wait_timeout is None else wait_timeout
    if timeout <= 0:
        raise TimeoutError("database pool initialization timed out")
    return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)


async def close_database_pools() -> None:
    """FastAPI lifespan 关闭阶段回收当前事件循环的全部池。"""

    registry = _POOL_REGISTRIES.pop(id(asyncio.get_running_loop()), None)
    if registry is None:
        return
    init_tasks = list(registry.initializing.values())
    registry.initializing.clear()
    for task in init_tasks:
        if not task.done():
            task.cancel()
    if init_tasks:
        await asyncio.gather(*init_tasks, return_exceptions=True)
    for pool in list(registry.pools.values()):
        try:
            async with asyncio.timeout(5.0):
                await pool.close()
        except Exception:
            try:
                pool.terminate()
            except Exception:
                pass
    registry.pools.clear()


class Database:
    def __init__(self, database_url: str, *, pool_config: DatabasePoolConfig | None = None) -> None:
        self._dsn = normalize_database_url(database_url)
        self._pool_config = pool_config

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
        cfg = self._pool_config or get_database_pool_config()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + cfg.connect_timeout + cfg.acquire_timeout
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise DatabaseUnavailable("Database unavailable")
        try:
            pool = await get_shared_pool(
                self._dsn,
                config=cfg,
                wait_timeout=min(cfg.connect_timeout, remaining),
            )
        except (*_CONNECT_ERRORS, TimeoutError):
            raise DatabaseUnavailable("Database unavailable") from None
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise DatabaseUnavailable("Database connection limit reached")
        try:
            async with pool.acquire(timeout=min(cfg.acquire_timeout, remaining)) as connection:
                try:
                    yield connection
                except _DATABASE_ERRORS:
                    raise DatabaseUnavailable("Database unavailable") from None
        except TimeoutError:
            raise DatabaseUnavailable("Database connection limit reached") from None
        except _DATABASE_ERRORS:
            raise DatabaseUnavailable("Database unavailable") from None
