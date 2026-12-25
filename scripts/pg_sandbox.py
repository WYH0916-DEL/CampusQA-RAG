"""一次性隔离 PostgreSQL 测试沙箱（纯标准库，系统 Python 3.12+ 可直接运行）。

通过 Docker 与容器内 psql 完成建库、授权、扩展、时区与自检，通过项目 uv 环境执行 Alembic
迁移，避免在宿主解释器直接 import asyncpg。任何输出与异常信息中的三个随机口令都会被脱敏。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "Backend"
PLATFORM_DIR = BACKEND_DIR / "platform"
DEPLOY_DIR = PLATFORM_DIR / "deploy"
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

IMAGE = "pgvector/pgvector:0.8.2-pg16-bookworm"
BOOTSTRAP_USER = "campusqa_bootstrap"
MIGRATION_USER = "campusqa_migrate"
RUNTIME_USER = "campusqa_app"
TIMEZONE = "Asia/Shanghai"

# (库键, 迁移/清理 DSN 环境变量, 运行 DSN 环境变量)
DSN_SUITE_LAYOUT: tuple[tuple[str, str, str], ...] = (
    ("ctr", "A08_CTR_DATABASE_URL", "A08_CTR_RUNTIME_DATABASE_URL"),
    ("mig", "A08_MIG_DATABASE_URL", "A08_MIG_RUNTIME_DATABASE_URL"),
    ("usr", "A08_USER_DATABASE_URL", "A08_USER_RUNTIME_DATABASE_URL"),
    ("auth", "CAMPUSQA_AUTH_TEST_DATABASE_URL", "CAMPUSQA_AUTH_TEST_APP_DATABASE_URL"),
)
DSN_ENV_NAMES: tuple[str, ...] = tuple(
    name for _, mig_name, app_name in DSN_SUITE_LAYOUT for name in (mig_name, app_name)
)
PRODUCTION_DSN_ENV_NAMES = ("DATABASE_URL", "CAMPUSQA_MIGRATION_DATABASE_URL")


class PgSandboxError(RuntimeError):
    """沙箱创建、校验或清理失败（消息已脱敏）。"""


def _pop_ci(env: dict[str, str], key: str) -> None:
    """按不区分大小写方式移除环境变量，兼容 Windows PATH/Env 键。"""
    upper = key.upper()
    for existing in list(env):
        if existing.upper() == upper:
            env.pop(existing, None)


def _set_env(env: dict[str, str], key: str, value: str) -> None:
    """设置环境变量且不留下大小写不同的重复键。"""
    _pop_ci(env, key)
    env[key] = value


def redact_secrets(text: str, passwords: Iterable[str]) -> str:
    """把文本中出现的所有非空口令及其 URL 编码形式替换为 ***。"""
    result = str(text)
    candidates: set[str] = set()
    for password in passwords:
        if isinstance(password, str) and password:
            candidates.add(password)
            encoded = quote(password, safe="")
            if encoded != password:
                candidates.add(encoded)
    for secret in sorted(candidates, key=len, reverse=True):
        result = result.replace(secret, "***")
    return result


def quote_ident(identifier: str) -> str:
    """安全引用 PostgreSQL 标识符。"""
    if not identifier or "\x00" in identifier:
        raise ValueError("PostgreSQL 标识符不能为空或包含 NUL 字符")
    return '"' + identifier.replace('"', '""') + '"'


def sql_literal(value: str) -> str:
    """生成 SQL 字符串字面量。"""
    return "'" + value.replace("'", "''") + "'"


def generate_database_names(token_hex: str | None = None) -> dict[str, str]:
    """生成四个互不相同且带 test_ 前缀的测试库名。"""
    suffix = token_hex if token_hex is not None else secrets.token_hex(4)
    if not re.fullmatch(r"[0-9a-fA-F]{8,64}", suffix):
        raise ValueError("库名随机后缀必须是 8～64 位十六进制字符")
    short = suffix.lower()[:8]
    names = {
        "ctr": f"test_{short}_ctr",
        "mig": f"test_{short}_mig",
        "usr": f"test_{short}_usr",
        "auth": f"test_{short}_auth",
    }
    if len(set(names.values())) != 4:
        raise ValueError("生成的测试库名不满足两两互斥")
    return names


def generate_passwords() -> tuple[str, str, str]:
    """生成三个互不相同的 48 位十六进制随机口令。"""
    while True:
        passwords = (
            secrets.token_hex(24),
            secrets.token_hex(24),
            secrets.token_hex(24),
        )
        if len(set(passwords)) == 3:
            return passwords


def _dsn(user: str, password: str, port: int, database: str) -> str:
    return (
        f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
        f"@127.0.0.1:{port}/{quote(database, safe='')}"
    )


def build_dsn_map(
    port: int,
    db_names: Mapping[str, str],
    migration_password: str,
    runtime_password: str,
) -> dict[str, str]:
    """按四套互斥库生成 8 个 DSN（迁移角色 campusqa_migrate，运行角色 campusqa_app）。"""
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError(f"非法宿主机端口：{port!r}")
    if not migration_password or not runtime_password:
        raise ValueError("迁移口令与运行口令均不能为空")
    for key, _, _ in DSN_SUITE_LAYOUT:
        database = db_names.get(key, "")
        if not database.startswith("test_"):
            raise ValueError(f"测试库名必须以 test_ 开头：{key}={database!r}")
    result: dict[str, str] = {}
    for key, mig_env, app_env in DSN_SUITE_LAYOUT:
        database = db_names[key]
        result[mig_env] = _dsn(MIGRATION_USER, migration_password, port, database)
        result[app_env] = _dsn(RUNTIME_USER, runtime_password, port, database)
    return result


def build_placeholder_dsn_map(port: int, db_names: Mapping[str, str]) -> dict[str, str]:
    """生成仅用于展示的口令占位 DSN，绝不接触真实口令。"""
    result: dict[str, str] = {}
    for key, mig_env, app_env in DSN_SUITE_LAYOUT:
        database = db_names[key]
        result[mig_env] = f"postgresql://{MIGRATION_USER}:***@127.0.0.1:{port}/{database}"
        result[app_env] = f"postgresql://{RUNTIME_USER}:***@127.0.0.1:{port}/{database}"
    return result


def build_sandbox_env(
    dsns: Mapping[str, str], base_env: Mapping[str, str] | None = None
) -> dict[str, str]:
    """构造注入 8 个沙箱 DSN 的子进程环境，不修改传入字典或父进程 os.environ。"""
    for name in DSN_ENV_NAMES:
        if not str(dsns.get(name, "")).strip():
            raise ValueError(f"缺少非空沙箱 DSN：{name}")
    env = dict(os.environ if base_env is None else base_env)
    for name in (*DSN_ENV_NAMES, *PRODUCTION_DSN_ENV_NAMES, "UV_DEFAULT_INDEX"):
        _pop_ci(env, name)
    _set_env(env, "PYTHONIOENCODING", "utf-8")
    _set_env(env, "CAMPUSQA_REQUIRE_DB_TESTS", "1")
    for name in DSN_ENV_NAMES:
        _set_env(env, name, dsns[name])
    return env


def alembic_subprocess_env(
    migration_dsn: str, base_env: Mapping[str, str] | None = None
) -> dict[str, str]:
    """构造 Alembic 迁移子进程环境：只设迁移 DSN，剥除生产与其它测试 DSN。"""
    if not migration_dsn.strip():
        raise ValueError("迁移 DSN 不能为空")
    env = dict(os.environ if base_env is None else base_env)
    for name in (*DSN_ENV_NAMES, *PRODUCTION_DSN_ENV_NAMES, "UV_DEFAULT_INDEX"):
        _pop_ci(env, name)
    _set_env(env, "PYTHONIOENCODING", "utf-8")
    _set_env(env, "CAMPUSQA_MIGRATION_DATABASE_URL", migration_dsn)
    return env


def parse_published_port(port_output: str) -> int:
    """从 `docker port <cid> 5432/tcp` 输出解析宿主机映射端口。"""
    candidates: list[tuple[int, int]] = []
    for line in port_output.splitlines():
        stripped = line.strip()
        if not stripped or ":" not in stripped:
            continue
        host, _, raw_port = stripped.rpartition(":")
        raw_port = raw_port.strip()
        if not raw_port.isdigit():
            continue
        port = int(raw_port)
        if 1 <= port <= 65535:
            priority = 0 if host.strip("[]") == "127.0.0.1" else 1
            candidates.append((priority, port))
    if not candidates:
        raise PgSandboxError(f"无法从 docker port 输出解析端口：{port_output.strip()!r}")
    candidates.sort()
    return candidates[0][1]


class PgSandbox(Mapping[str, str]):
    """一次性 PG 沙箱上下文管理器。

    `with PgSandbox() as sandbox:` 返回的对象本身支持 Mapping（直接索引/迭代即 8 个 DSN），
    同时也可通过 `sandbox.dsns` 取得独立的 DSN 字典。
    """

    def __init__(
        self,
        *,
        image: str = IMAGE,
        ready_timeout: float = 90.0,
        runner: Any = None,
    ) -> None:
        self.image = image
        self.ready_timeout = float(ready_timeout)
        self._runner = runner if runner is not None else subprocess.run
        self.name = f"campusqa-sbx-{secrets.token_hex(4)}"
        self.label_uuid = str(uuid.uuid4())
        (
            self.bootstrap_password,
            self.migration_password,
            self.runtime_password,
        ) = generate_passwords()
        self.db_names = generate_database_names()
        self.container_id: str | None = None
        self.port: int | None = None
        self.server_version = ""
        self.dsns: dict[str, str] = {}
        self._started = False
        self._closed = False

    def __getitem__(self, key: str) -> str:
        return self.dsns[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.dsns)

    def __len__(self) -> int:
        return len(self.dsns)

    @property
    def passwords(self) -> tuple[str, str, str]:
        """返回三个口令，仅供内部脱敏与连接参数使用。"""
        return (
            self.bootstrap_password,
            self.migration_password,
            self.runtime_password,
        )

    def redact(self, text: str) -> str:
        """使用本沙箱的三个随机口令执行脱敏。"""
        return redact_secrets(text, self.passwords)

    def _docker_env(self) -> dict[str, str]:
        env = dict(os.environ)
        _pop_ci(env, "UV_DEFAULT_INDEX")
        _set_env(env, "PYTHONIOENCODING", "utf-8")
        if os.name == "nt" or os.environ.get("MSYSTEM"):
            _set_env(env, "MSYS_NO_PATHCONV", "1")
        return env

    def _invoke(
        self,
        argv: list[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        timeout: float = 120.0,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        """执行 list 参数子进程；任何错误信息先脱敏，不抛带原始 argv 的异常。"""
        run_env = dict(env) if env is not None else self._docker_env()
        try:
            proc = self._runner(
                list(argv),
                env=run_env,
                cwd=str(cwd) if cwd is not None else None,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except Exception as exc:
            safe_detail = self.redact(f"{type(exc).__name__}: {exc}")
            raise PgSandboxError(f"子进程调用异常（{argv[0]}）：{safe_detail}") from None
        if check and proc.returncode != 0:
            raw_detail = (proc.stderr or "").strip() or (proc.stdout or "").strip()
            safe_detail = self.redact(raw_detail)[-4000:]
            raise PgSandboxError(
                f"命令失败（退出码 {proc.returncode}，程序 {argv[0]} "
                f"子命令 {argv[1] if len(argv) > 1 else ''}）：\n{safe_detail}"
            )
        return proc

    def _psql_argv(self, db: str, user: str, password: str) -> list[str]:
        return [
            "docker",
            "exec",
            "-e",
            f"PGPASSWORD={password}",
            self._require_cid(),
            "psql",
            "-X",
            "-q",
            "-w",
            "-h",
            "127.0.0.1",
            "-U",
            user,
            "-d",
            db,
            "-v",
            "ON_ERROR_STOP=1",
            "-tA",
        ]

    def _psql(
        self,
        *,
        db: str,
        user: str,
        password: str,
        sql: str,
        timeout: float = 60.0,
        check: bool = True,
    ) -> str:
        argv = [*self._psql_argv(db, user, password), "-c", sql]
        proc = self._invoke(argv, timeout=timeout, check=check)
        return (proc.stdout or "").strip()

    def _require_cid(self) -> str:
        if not self.container_id:
            raise PgSandboxError("沙箱容器尚未创建")
        return self.container_id

    def _bootstrap_psql(self, db: str, sql: str, *, timeout: float = 60.0) -> str:
        return self._psql(
            db=db,
            user=BOOTSTRAP_USER,
            password=self.bootstrap_password,
            sql=sql,
            timeout=timeout,
        )

    def _migrate_psql(self, db: str, sql: str, *, timeout: float = 60.0) -> str:
        return self._psql(
            db=db,
            user=MIGRATION_USER,
            password=self.migration_password,
            sql=sql,
            timeout=timeout,
        )

    def _create_container(self) -> None:
        entrypoint = DEPLOY_DIR / "database-entrypoint.sh"
        bootstrap_sql = DEPLOY_DIR / "bootstrap.sql"
        for required in (entrypoint, bootstrap_sql):
            if not required.is_file():
                raise PgSandboxError(f"缺少数据库引导文件：{required}")
        inspect_image = self._invoke(
            ["docker", "image", "inspect", self.image], check=False, timeout=30
        )
        if inspect_image.returncode != 0:
            raise PgSandboxError(f"本地缺少镜像 {self.image}，请先执行 docker pull {self.image}")

        entrypoint_src = entrypoint.resolve().as_posix()
        bootstrap_src = bootstrap_sql.resolve().as_posix()
        argv = [
            "docker",
            "run",
            "-d",
            "--name",
            self.name,
            "--label",
            f"campusqa.sandbox={self.label_uuid}",
            "-p",
            "127.0.0.1::5432",
            "-v",
            f"{entrypoint_src}:/usr/local/bin/campusqa-entrypoint.sh:ro",
            "-v",
            f"{bootstrap_src}:/docker-entrypoint-initdb.d/10-campusqa.sql:ro",
            "--entrypoint",
            "sh",
            "-e",
            f"POSTGRES_DB={self.db_names['ctr']}",
            "-e",
            f"POSTGRES_USER={BOOTSTRAP_USER}",
            "-e",
            f"POSTGRES_PASSWORD={self.bootstrap_password}",
            "-e",
            "POSTGRES_HOST_AUTH_METHOD=scram-sha-256",
            "-e",
            f"CAMPUSQA_DB_MIGRATION_PASSWORD={self.migration_password}",
            "-e",
            f"CAMPUSQA_DB_RUNTIME_PASSWORD={self.runtime_password}",
            self.image,
            "/usr/local/bin/campusqa-entrypoint.sh",
            "postgres",
        ]
        proc = self._invoke(argv, timeout=120)
        cid = (proc.stdout or "").strip().splitlines()[-1].strip()
        if not re.fullmatch(r"[0-9a-fA-F]{12,64}", cid):
            raise PgSandboxError("docker run 未返回合法的容器 ID")
        self.container_id = cid

    def _resolve_port(self) -> None:
        cid = self._require_cid()
        proc = self._invoke(["docker", "port", cid, "5432/tcp"], timeout=30)
        self.port = parse_published_port(proc.stdout or "")

    def _container_status(self) -> str:
        proc = self._invoke(
            ["docker", "inspect", "--format", "{{.State.Status}}", self._require_cid()],
            check=False,
            timeout=15,
        )
        return (proc.stdout or "").strip() if proc.returncode == 0 else "missing"

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + self.ready_timeout
        probe_sql = (
            "SELECT rolname FROM pg_roles "
            "WHERE rolname IN ('campusqa_migrate', 'campusqa_app') ORDER BY rolname"
        )
        while True:
            status = self._container_status()
            if status in {"exited", "dead", "missing"}:
                raise PgSandboxError(f"数据库容器未进入就绪状态，当前状态：{status}")
            argv = [
                *self._psql_argv("postgres", BOOTSTRAP_USER, self.bootstrap_password),
                "-c",
                probe_sql,
            ]
            proc = self._invoke(argv, check=False, timeout=15)
            roles = set((proc.stdout or "").split())
            if proc.returncode == 0 and {"campusqa_migrate", "campusqa_app"} <= roles:
                return
            if time.monotonic() >= deadline:
                raise PgSandboxError(f"等待 PostgreSQL TCP 就绪超时（{self.ready_timeout:.0f} 秒）")
            time.sleep(0.5)

    def _query_server_version(self) -> None:
        self.server_version = self._bootstrap_psql("postgres", "SHOW server_version")

    def _create_databases(self) -> None:
        for key in ("mig", "usr", "auth"):
            db = self.db_names[key]
            self._bootstrap_psql("postgres", f"CREATE DATABASE {quote_ident(db)}")
            statements = [
                f"REVOKE ALL ON DATABASE {quote_ident(db)} FROM PUBLIC",
                f"GRANT CONNECT ON DATABASE {quote_ident(db)} TO {MIGRATION_USER}, {RUNTIME_USER}",
                "REVOKE ALL ON SCHEMA public FROM PUBLIC",
                f"GRANT USAGE, CREATE ON SCHEMA public TO {MIGRATION_USER}",
                f"GRANT USAGE ON SCHEMA public TO {RUNTIME_USER}",
                f"ALTER DATABASE {quote_ident(db)} SET timezone = '{TIMEZONE}'",
                "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public",
                "CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public",
            ]
            for sql in statements:
                self._bootstrap_psql(db, sql)

        for db in self.db_names.values():
            # 首个库已由 bootstrap.sql 初始化，再用 IF NOT EXISTS 幂等确认扩展存在。
            self._bootstrap_psql(db, "CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            self._bootstrap_psql(db, "CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
            ext_count = self._bootstrap_psql(
                db,
                "SELECT count(*) FROM pg_extension WHERE extname IN ('vector', 'pg_trgm')",
            )
            if ext_count.strip() != "2":
                raise PgSandboxError(f"数据库 {db} 扩展校验失败：期望 2，实际 {ext_count}")

    def _alembic_base_command(self) -> list[str]:
        return [
            "uv",
            "run",
            "--locked",
            "--python",
            "3.13",
            "--project",
            str(PLATFORM_DIR.resolve()),
            "--extra",
            "migrations",
            "python",
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_INI.resolve()),
        ]

    def _run_migrations(self) -> None:
        for _, mig_env, _ in DSN_SUITE_LAYOUT:
            dsn = self.dsns[mig_env]
            env = alembic_subprocess_env(dsn)
            self._invoke(
                [*self._alembic_base_command(), "upgrade", "head"],
                env=env,
                cwd=BACKEND_DIR,
                timeout=600,
            )

    def expected_head(self) -> str:
        """读取当前 Alembic 迁移链的唯一 head 编号（离线读取脚本目录）。"""
        env = dict(os.environ)
        _pop_ci(env, "UV_DEFAULT_INDEX")
        for name in (*DSN_ENV_NAMES, *PRODUCTION_DSN_ENV_NAMES):
            _pop_ci(env, name)
        _set_env(env, "PYTHONIOENCODING", "utf-8")
        proc = self._invoke(
            [*self._alembic_base_command(), "heads"],
            env=env,
            cwd=BACKEND_DIR,
            timeout=120,
        )
        heads = re.findall(r"^(\S+)\s+\(head\)", proc.stdout or "", flags=re.MULTILINE)
        if len(heads) != 1:
            raise PgSandboxError(f"预期迁移链为单 head，实际输出：{(proc.stdout or '').strip()}")
        return heads[0]

    def calibrate_table(self, db: str, table: str, column: str) -> None:
        """对单张表的 identity/serial 列校准序列，保证下一次 nextval 大于已有最大值。"""
        relation = f"public.{quote_ident(table)}"
        seq_expr = f"pg_get_serial_sequence({sql_literal(relation)}, {sql_literal(column)})"
        max_expr = f"MAX({quote_ident(column)})"
        table_ref = f"{quote_ident('public')}.{quote_ident(table)}"
        sql = (
            f"SELECT setval({seq_expr}, "
            f"CASE WHEN COALESCE({max_expr}, 0) <= 0 THEN 1 ELSE {max_expr} END, "
            f"COALESCE({max_expr}, 0) > 0) FROM {table_ref}"
        )
        self._bootstrap_psql(db, sql)

    def calibrate_sequences(self, db_key: str | None = None) -> None:
        """校准指定测试库（默认全部 4 库）public 模式下所有自增/identity 列序列。"""
        keys = [db_key] if db_key is not None else [key for key, _, _ in DSN_SUITE_LAYOUT]
        query = (
            "SELECT COALESCE("
            "json_agg(json_build_array(table_name, column_name) "
            "ORDER BY table_name, ordinal_position), '[]'::json) "
            "FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "AND (is_identity = 'YES' OR column_default LIKE 'nextval(%')"
        )
        for key in keys:
            if key not in self.db_names:
                raise ValueError(f"未知沙箱库键：{key}")
            db = self.db_names[key]
            raw = self._bootstrap_psql(db, query, timeout=60)
            rows = json.loads(raw or "[]")
            for table, column in rows:
                self.calibrate_table(db, str(table), str(column))

    def start(self) -> PgSandbox:
        """拉起容器、建 4 库、迁移到 head 并校准序列；失败先打脱敏日志再销毁。"""
        if self._started and self.container_id:
            return self
        self._closed = False
        try:
            self._create_container()
            self._resolve_port()
            if self.port is None:
                raise PgSandboxError("容器端口解析后仍为空")
            self.dsns = build_dsn_map(
                self.port,
                self.db_names,
                self.migration_password,
                self.runtime_password,
            )
            self._wait_ready()
            self._query_server_version()
            self._create_databases()
            self._run_migrations()
            self.calibrate_sequences()
            self._started = True
            return self
        except BaseException:
            logs = self._tail_logs(50)
            if logs.strip():
                safe_logs = self.redact(logs)[-12000:]
                sys.stderr.write("[pg_sandbox] 启动失败，容器最近 50 行日志（已脱敏）：\n")
                sys.stderr.write(safe_logs + "\n")
            try:
                self.close()
            except Exception as cleanup_exc:
                sys.stderr.write(
                    "[pg_sandbox] 启动失败后的容器清理异常：" + self.redact(str(cleanup_exc)) + "\n"
                )
            raise

    def _tail_logs(self, lines: int) -> str:
        if not self.container_id:
            return ""
        try:
            proc = self._invoke(
                ["docker", "logs", "--tail", str(lines), self.container_id],
                check=False,
                timeout=30,
            )
        except PgSandboxError:
            return ""
        return (proc.stdout or "") + (proc.stderr or "")

    def _owned_container_ids_by_label(self) -> list[str]:
        proc = self._invoke(
            [
                "docker",
                "ps",
                "-aq",
                "--filter",
                f"label=campusqa.sandbox={self.label_uuid}",
            ],
            check=False,
            timeout=30,
        )
        if proc.returncode != 0:
            return []
        return [
            token
            for token in (proc.stdout or "").split()
            if re.fullmatch(r"[0-9a-fA-F]{12,64}", token)
        ]

    def close(self) -> None:
        """按精确容器 ID 强制删除并断言不存在；幂等，绝不按模糊名字删除。"""
        if self._closed:
            return
        candidates: list[str] = []
        if self.container_id and re.fullmatch(r"[0-9a-fA-F]{12,64}", self.container_id):
            candidates.append(self.container_id)
        else:
            candidates.extend(self._owned_container_ids_by_label())

        for cid in candidates:
            self._invoke(["docker", "rm", "-f", "-v", cid], check=False, timeout=60)
            inspect = self._invoke(
                ["docker", "container", "inspect", cid],
                check=False,
                timeout=30,
            )
            if inspect.returncode == 0:
                raise PgSandboxError(f"沙箱容器删除后仍存在：{cid[:12]}")

        remaining = self._owned_container_ids_by_label()
        if remaining:
            raise PgSandboxError(
                "仍发现带本沙箱标签的残留容器：" + ", ".join(c[:12] for c in remaining)
            )
        self._started = False
        self._closed = True

    def self_check(self) -> dict[str, Any]:
        """在运行中的沙箱上执行隔离、迁移、角色、时区与序列防碰撞自检。"""
        db_values = list(self.db_names.values())
        if len(set(db_values)) != 4 or not all(db.startswith("test_") for db in db_values):
            raise PgSandboxError("4 个测试库名未满足 test_ 前缀且两两不同")

        head = self.expected_head()
        for key, database in self.db_names.items():
            version = self._bootstrap_psql(
                database, "SELECT version_num FROM public.alembic_version"
            )
            if version != head:
                raise PgSandboxError(
                    f"库 {key}({database}) alembic_version={version} 与 head {head} 不一致"
                )
            identity_row = self._psql(
                db=database,
                user=RUNTIME_USER,
                password=self.runtime_password,
                sql=(
                    "SELECT current_user || '|' || current_database() || '|' "
                    "|| current_setting('TimeZone')"
                ),
            )
            parts = identity_row.split("|")
            if parts != [RUNTIME_USER, database, TIMEZONE]:
                raise PgSandboxError(f"库 {database} 运行角色/时区校验失败：{identity_row!r}")

        db = self.db_names["ctr"]
        temp_priv = self._migrate_psql(
            db,
            "SELECT has_database_privilege(current_user, current_database(), 'TEMP')",
        )
        if temp_priv != "f":
            raise PgSandboxError(
                f"预期 campusqa_migrate 无 TEMP 权限（与官方 bootstrap 一致），实际为 {temp_priv!r}"
            )
        probe = "public._seq_probe"
        next_id: int | None = None
        dropped = False
        self._migrate_psql(db, f"DROP TABLE IF EXISTS {probe}")
        try:
            # bootstrap 撤销了 PUBLIC 的 TEMP 权限，因此权限自检必须建普通表而非 TEMP TABLE。
            self._migrate_psql(
                db,
                f"CREATE TABLE {probe} ("
                "id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, label text NOT NULL)",
            )
            self._migrate_psql(
                db,
                f"INSERT INTO {probe} (id, label) OVERRIDING SYSTEM VALUE "
                "VALUES (1, 'explicit-low'), (41, 'explicit-high')",
            )
            self.calibrate_table(db, "_seq_probe", "id")
            raw_id = self._migrate_psql(
                db,
                f"INSERT INTO {probe} (label) VALUES ('after-calibration') RETURNING id",
            )
            next_id = int(raw_id.strip())
            if next_id <= 41:
                raise PgSandboxError(f"序列校准后自增值未大于最大值：{next_id}")
        finally:
            self._migrate_psql(db, f"DROP TABLE IF EXISTS {probe}")
            gone = self._migrate_psql(db, f"SELECT to_regclass('{probe}') IS NULL")
            dropped = gone == "t"
        if not dropped:
            raise PgSandboxError("自检临时表清理失败")

        return {
            "alembicHead": head,
            "databases": dict(self.db_names),
            "serverVersion": self.server_version,
            "port": self.port,
            "timezone": TIMEZONE,
            "migrateTempPrivilege": temp_priv == "t",
            "seqProbeNextId": next_id,
            "probeTableDropped": dropped,
            "runtimeRoleVerified": RUNTIME_USER,
        }

    def non_sensitive_summary(self) -> dict[str, Any]:
        """返回可安全打印的摘要（不含真实口令与真实 DSN）。"""
        return {
            "image": self.image,
            "containerName": self.name,
            "containerIdShort": self.container_id[:12] if self.container_id else None,
            "port": self.port,
            "serverVersion": self.server_version,
            "databases": dict(self.db_names),
        }

    def __enter__(self) -> PgSandbox:
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        try:
            self.close()
        finally:
            self._started = False
        return False


def _configure_console_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def run_self_check_cli() -> int:
    """执行 self-check 子命令并确保容器销毁。"""
    sandbox = PgSandbox()
    cid = ""
    try:
        with sandbox as active:
            result = active.self_check()
            cid = active.container_id or ""
        if cid:
            inspect = sandbox._invoke(
                ["docker", "container", "inspect", cid], check=False, timeout=30
            )
            if inspect.returncode == 0:
                raise PgSandboxError(f"退出上下文后容器仍存在：{cid[:12]}")
        summary = {
            **result,
            "containerIdShort": cid[:12],
            "containerRemoved": True,
            "passwordsPrinted": False,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"[pg_sandbox] self-check 全部通过；容器 {cid[:12]} 已销毁并核实不存在。")
        return 0
    except PgSandboxError as exc:
        print(f"[pg_sandbox] self-check 失败：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(
            f"[pg_sandbox] self-check 未预期失败：{sandbox.redact(f'{type(exc).__name__}: {exc}')}",
            file=sys.stderr,
        )
        return 1


def run_command_cli(command: list[str], keep: bool) -> int:
    """在注入 8 个 DSN 的子进程环境中执行命令并透传退出码。"""
    argv = list(command)
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv or argv[0].startswith("-"):
        print(
            "用法错误：请在 run 后使用 `python scripts/pg_sandbox.py run [--keep] -- <命令...>`。",
            file=sys.stderr,
        )
        return 2

    sandbox = PgSandbox()
    try:
        sandbox.start()
    except PgSandboxError as exc:
        print(f"[pg_sandbox] 沙箱启动失败：{sandbox.redact(str(exc))}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(
            f"[pg_sandbox] 沙箱启动未知异常：{sandbox.redact(str(exc))}",
            file=sys.stderr,
        )
        return 1

    child_rc = 1
    cleanup_text = ""
    try:
        summary = sandbox.non_sensitive_summary()
        print(
            f"[pg_sandbox] 沙箱已就绪：image={summary['image']}，"
            f"server={summary['serverVersion']}，port={summary['port']}，"
            f"容器={summary['containerIdShort']}"
        )
        print(
            "[pg_sandbox] 测试库："
            + "、".join(f"{k}={v}" for k, v in sandbox.db_names.items())
            + "（8 个 DSN 已注入子进程，终端不回显口令）"
        )
        sys.stdout.flush()
        env = build_sandbox_env(sandbox.dsns)
        try:
            # 子进程继承当前工作目录与标准输入输出，实时显示 pytest 输出。
            proc = sandbox._runner(argv, env=env, check=False, shell=False)
            child_rc = int(proc.returncode)
        except OSError as exc:
            print(
                f"[pg_sandbox] 子命令启动失败：{sandbox.redact(str(exc))}",
                file=sys.stderr,
            )
            child_rc = 127
    except KeyboardInterrupt:
        child_rc = 130
    finally:
        if keep:
            cleanup_text = "按 --keep 保留（需手动清理）"
        else:
            try:
                sandbox.close()
                cleanup_text = "已执行 docker rm -f -v 并断言容器不存在"
            except Exception as exc:
                cleanup_text = f"清理失败：{sandbox.redact(str(exc))}"
                if child_rc == 0:
                    child_rc = 1

        summary = sandbox.non_sensitive_summary()
        print("\n[pg_sandbox] 非敏感运行摘要：")
        print(f"  镜像 / 版本：{summary['image']} / {summary['serverVersion'] or '未获取'}")
        print(f"  宿主机端口：{summary['port']}")
        print(f"  容器 ID 前 12 位：{summary['containerIdShort']}")
        print(f"  库名清单：{', '.join(sandbox.db_names.values())}")
        placeholders = build_placeholder_dsn_map(sandbox.port or 0, sandbox.db_names)
        print("  DSN 占位形式（口令仅以 *** 表示）：")
        for _, mig_name, app_name in DSN_SUITE_LAYOUT:
            print(f"    {mig_name}={placeholders[mig_name]}")
            print(f"    {app_name}={placeholders[app_name]}")
        print(f"  容器清理结果：{cleanup_text}")
        print(f"  子命令退出码：{child_rc}")
        if keep:
            print(f"  手动清理命令：docker rm -f -v {sandbox.container_id}")
    return child_rc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CampusQA 一次性隔离 PostgreSQL 测试沙箱（纯标准库，输出自动脱敏）"
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("self-check", help="拉起沙箱并自检迁移、4 库互斥、角色、时区与序列防碰撞")

    run_parser = sub.add_parser(
        "run", help="拉起沙箱，在注入 8 个 DSN 的子进程环境中执行命令并透传退出码"
    )
    run_parser.add_argument(
        "--keep",
        action="store_true",
        help="命令结束后保留容器（启动失败仍会清理），终端给出手动清理命令",
    )
    run_parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        metavar="COMMAND",
        help="位于 -- 之后要执行的命令（list argv 执行，不经 shell 拼接）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_console_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "self-check":
        return run_self_check_cli()
    if args.subcommand == "run":
        return run_command_cli(args.command, args.keep)
    parser.error(f"未知子命令：{args.subcommand}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
