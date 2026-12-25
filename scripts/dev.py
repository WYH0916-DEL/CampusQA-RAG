"""CampusQA-RAG 统一跨平台工程入口（纯 Python 标准库，系统 Python 3.12+ 可运行）。

所有外部命令均以 list argv 调用 subprocess（绝不 shell=True 拼接字符串），子进程退出码
原样透传；后端 uv 子进程统一剥除 UV_DEFAULT_INDEX 并注入 PYTHONIOENCODING=utf-8。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT / "Backend"
FRONTEND_DIR = ROOT / "Frontend"

NVM_FALLBACK_DIR = r"D:\nvm\v24.22.3"


def _version_sort_key(path: Path) -> tuple[int, ...]:
    parts = re.findall(r"\d+", path.parent.parent.name)
    return tuple(int(p) for p in parts) if parts else (0,)


def _discover_node24_dir(environ: Mapping[str, str] | None = None) -> str:
    """发现 Node 24 目录：环境变量 > 本机 nvm 已安装目录 > PATH 上 node 所在目录 > 回退默认。"""
    source = os.environ if environ is None else environ
    override = source.get("CAMPUSQA_NODE24_DIR")
    if override and str(override).strip():
        return str(override)
    exe_name = "node.exe" if os.name == "nt" else "node"
    sub = "" if os.name == "nt" else "bin"
    candidates: list[Path] = []
    for key in ("NVM_SYMLINK", "NVM_HOME"):
        val = source.get(key)
        if val and str(val).strip():
            candidates.append(Path(val))
    candidates.append(Path(NVM_FALLBACK_DIR))
    for base in candidates:
        node_dir = base / sub if sub else base
        if (node_dir / exe_name).is_file():
            return str(node_dir)
    found_node = shutil.which("node", path=source.get("PATH") or source.get("Path"))
    if found_node:
        return str(Path(found_node).resolve().parent)
    return NVM_FALLBACK_DIR


def _corepack_cache_roots(environ: Mapping[str, str]) -> list[Path]:
    roots: list[Path] = []
    local_app_data = environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(Path(local_app_data) / "node" / "corepack" / "v1" / "pnpm")
    home = Path(environ.get("HOME") or str(Path.home()))
    roots.append(home / ".cache" / "node" / "corepack" / "v1" / "pnpm")
    roots.append(home / "Library" / "Caches" / "node" / "corepack" / "v1" / "pnpm")
    return roots


def _discover_pnpm_mjs(environ: Mapping[str, str] | None = None) -> str:
    """发现 pnpm.mjs：环境变量 > 当前用户 corepack 缓存最新版本 > 当前用户目录默认预期路径。"""
    source = os.environ if environ is None else environ
    override = source.get("CAMPUSQA_PNPM_MJS")
    if override and str(override).strip():
        return str(override)
    for root in _corepack_cache_roots(source):
        if root.is_dir():
            matches = [p for p in root.glob("*/bin/pnpm.mjs") if p.is_file()]
            if matches:
                return str(sorted(matches, key=_version_sort_key, reverse=True)[0])
    local_app_data = source.get("LOCALAPPDATA")
    base = (
        Path(local_app_data)
        if local_app_data
        else Path(source.get("HOME") or str(Path.home())) / ".cache"
    )
    return str(base / "node" / "corepack" / "v1" / "pnpm" / "12.30.1" / "bin" / "pnpm.mjs")


# 默认常量别名：模块加载时按当前运行环境自动发现（不绑定作者个人绝对路径）。
# 运行期请优先调用 node24_dir()/pnpm_mjs_path() 以响应环境变量覆盖。
DEFAULT_NODE24_DIR = _discover_node24_dir()
DEFAULT_PNPM_MJS = _discover_pnpm_mjs()
NODE24_DIR = Path(DEFAULT_NODE24_DIR)
PNPM_MJS = Path(DEFAULT_PNPM_MJS)
UV_RUN_BASE: tuple[str, ...] = ("uv", "run", "--locked", "--python", "3.13")

DSN_ENV_NAMES: tuple[str, ...] = (
    "A08_CTR_DATABASE_URL",
    "A08_CTR_RUNTIME_DATABASE_URL",
    "A08_MIG_DATABASE_URL",
    "A08_MIG_RUNTIME_DATABASE_URL",
    "A08_USER_DATABASE_URL",
    "A08_USER_RUNTIME_DATABASE_URL",
    "CAMPUSQA_AUTH_TEST_DATABASE_URL",
    "CAMPUSQA_AUTH_TEST_APP_DATABASE_URL",
)
OFFLINE_STRIP_ENV_NAMES: tuple[str, ...] = (
    *DSN_ENV_NAMES,
    "CAMPUSQA_REQUIRE_DB_TESTS",
    "DATABASE_URL",
    "CAMPUSQA_MIGRATION_DATABASE_URL",
)

RUFF_STAGES: tuple[tuple[str, Path, tuple[str, ...]], ...] = (
    ("ctr-client", BACKEND_DIR / "ctr-client", ("app", "tests")),
    ("user-client", BACKEND_DIR / "user-client", ("app", "tests")),
    ("platform", BACKEND_DIR / "platform", ("src", "tests")),
)


class DevToolError(RuntimeError):
    """工程入口环境或执行检查失败。"""


def _pop_ci(env: dict[str, str], key: str) -> None:
    """按不区分大小写方式移除环境变量键。"""
    upper = key.upper()
    for existing in list(env):
        if existing.upper() == upper:
            env.pop(existing, None)


def _set_env(env: dict[str, str], key: str, value: str) -> None:
    _pop_ci(env, key)
    env[key] = value


def node24_dir(environ: Mapping[str, str] | None = None) -> Path:
    """解析 Node 24 安装目录（支持 CAMPUSQA_NODE24_DIR 覆盖）。"""
    source = os.environ if environ is None else environ
    return Path(source.get("CAMPUSQA_NODE24_DIR") or DEFAULT_NODE24_DIR)


def pnpm_mjs_path(environ: Mapping[str, str] | None = None) -> Path:
    """解析 pnpm.mjs 路径（支持 CAMPUSQA_PNPM_MJS 覆盖）。"""
    source = os.environ if environ is None else environ
    return Path(source.get("CAMPUSQA_PNPM_MJS") or DEFAULT_PNPM_MJS)


def node24_executable(environ: Mapping[str, str] | None = None) -> Path:
    """返回 Node 24 可执行文件路径。"""
    return node24_dir(environ) / ("node.exe" if os.name == "nt" else "node")


def build_base_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """基础后端/脚本子进程 env：移除 UV_DEFAULT_INDEX，注入 PYTHONIOENCODING=utf-8。"""
    env = dict(os.environ if environ is None else environ)
    _pop_ci(env, "UV_DEFAULT_INDEX")
    _set_env(env, "PYTHONIOENCODING", "utf-8")
    return env


def build_backend_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """后端 uv 子进程统一环境。"""
    return build_base_env(environ)


def build_frontend_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """前端子进程环境：把 Node24 目录放到 PATH 最前（不污染调用方字典）。"""
    env = build_base_env(environ)
    node_dir = str(node24_dir(environ))
    path_key = next((k for k in env if k.upper() == "PATH"), "PATH")
    old_value = env.get(path_key, "")
    old_parts = [part for part in old_value.split(os.pathsep) if part]
    node_norm = os.path.normcase(os.path.normpath(node_dir))
    kept = [part for part in old_parts if os.path.normcase(os.path.normpath(part)) != node_norm]
    _pop_ci(env, path_key)
    env["PATH"] = os.pathsep.join([node_dir, *kept])
    return env


def build_offline_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """无库回归环境：剥除 8 个测试 DSN、REQUIRE_DB_TESTS 与生产迁移/连接变量。"""
    env = build_backend_env(environ)
    for name in OFFLINE_STRIP_ENV_NAMES:
        _pop_ci(env, name)
    return env


def build_pg_env(
    dsns: Mapping[str, str], environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    """真库回归子进程环境：注入 8 个 DSN 与 REQUIRE=1，剥除生产 URL 与 UV 镜像索引。"""
    for name in DSN_ENV_NAMES:
        if not str(dsns.get(name, "")).strip():
            raise ValueError(f"缺少非空 DSN：{name}")
    env = build_backend_env(environ)
    for name in (*DSN_ENV_NAMES, "DATABASE_URL", "CAMPUSQA_MIGRATION_DATABASE_URL"):
        _pop_ci(env, name)
    for name in DSN_ENV_NAMES:
        _set_env(env, name, dsns[name])
    _set_env(env, "CAMPUSQA_REQUIRE_DB_TESTS", "1")
    return env


def validate_node24_version(version_output: str) -> str:
    """校验版本字符串主版本必须为 24，返回规范化 vX.Y.Z；非法时抛中文异常。"""
    raw = (version_output or "").strip()
    match = re.search(r"\bv?(\d+)\.(\d+)\.(\d+)\b", raw)
    if not match:
        raise DevToolError(f"无法解析 Node 版本输出：{raw!r}（期望形如 v24.22.3）")
    major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
    normalized = f"v{major}.{minor}.{patch}"
    if major != 24:
        raise DevToolError(
            f"Node 主版本必须为 24，实际为 {normalized}。"
            "请通过环境变量 CAMPUSQA_NODE24_DIR 指向 Node 24 安装目录。"
        )
    return normalized


def check_node24(environ: Mapping[str, str] | None = None, runner: Any = None) -> str:
    """运行 node --version 并确认主版本为 24；runner 可注入以便测试 mock。"""
    run = runner if runner is not None else subprocess.run
    exe = node24_executable(environ)
    try:
        proc = run(
            [str(exe), "--version"],
            env=build_frontend_env(environ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
    except Exception as exc:
        raise DevToolError(
            f"无法执行 Node 24（{exe}）：{type(exc).__name__}: {exc}。"
            "请检查 CAMPUSQA_NODE24_DIR 配置。"
        ) from None
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise DevToolError(f"node --version 执行失败（退出码 {proc.returncode}）：{detail}")
    return validate_node24_version(proc.stdout or proc.stderr)


def _load_sibling_module(name: str) -> ModuleType:
    """按文件路径加载 scripts 下同目录模块，避免包名冲突。"""
    cache_key = f"campusqa_script_{name}"
    cached = sys.modules.get(cache_key)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(cache_key, SCRIPT_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise DevToolError(f"无法加载工具模块：{name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[cache_key] = module
    spec.loader.exec_module(module)
    return module


def _run_streamed(
    argv: list[str], *, cwd: Path, env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    """执行命令并回显全部输出，同时保留文本用于解析 pytest 摘要。"""
    print(f"[dev] 执行：{' '.join(argv)}（cwd={cwd}）", flush=True)
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd),
            env=dict(env),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            shell=False,
        )
    except OSError as exc:
        raise DevToolError(
            f"启动子进程失败（{argv[0]}，cwd={cwd}）：{type(exc).__name__}: {exc}"
        ) from None
    if proc.stdout:
        sys.stdout.write(proc.stdout)
        sys.stdout.flush()
    if proc.stderr:
        sys.stderr.write(proc.stderr)
        sys.stderr.flush()
    return proc


def parse_pytest_counts(output: str) -> dict[str, int] | None:
    """从 pytest 输出中解析最后一行统计，返回 passed/skipped/failed/error 计数。"""
    pattern = re.compile(r"(\d+)\s+(passed|skipped|failed|errors?)\b")
    for line in reversed(output.splitlines()):
        matches = pattern.findall(line)
        if not matches:
            continue
        if " in " not in line and "=" not in line:
            continue
        counts = {"passed": 0, "skipped": 0, "failed": 0, "error": 0}
        for raw_num, label in matches:
            key = "error" if label.startswith("error") else label
            counts[key] = counts.get(key, 0) + int(raw_num)
        return counts
    return None


def _format_counts(counts: dict[str, int] | None) -> str:
    if counts is None:
        return "passed=未解析 skipped=未解析 failed=未解析"
    return (
        f"passed={counts['passed']} skipped={counts['skipped']} "
        f"failed={counts['failed'] + counts['error']} "
        f"(其中 error={counts['error']})"
    )


def _run_ruff_stages() -> list[tuple[str, int]]:
    results: list[tuple[str, int]] = []
    for label, cwd, paths in RUFF_STAGES:
        argv = [*UV_RUN_BASE, "ruff", "check", *paths]
        print(f"\n[ruff] === 阶段 {label}: ruff check {' '.join(paths)} ===", flush=True)
        try:
            proc = _run_streamed(argv, cwd=cwd, env=build_backend_env())
            rc = proc.returncode
        except DevToolError as exc:
            print(f"[ruff] {label} 启动失败：{exc}", file=sys.stderr)
            rc = 1
        results.append((label, rc))
        print(f"[ruff] {label} 结束，退出码 {rc}", flush=True)
    return results


def _first_nonzero(results: list[tuple[str, int]]) -> int:
    for _, rc in results:
        if rc != 0:
            return rc
    return 0


def cmd_doctor(_args: argparse.Namespace) -> int:
    """只读体检并输出 Markdown 表格；绝不读取或输出 .env。"""
    rows: list[tuple[str, str, str]] = []

    def git_out(*git_args: str) -> tuple[int, str]:
        try:
            proc = subprocess.run(
                ["git", *git_args],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
            return proc.returncode, (proc.stdout or proc.stderr or "").strip()
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, f"{type(exc).__name__}: {exc}"

    rc, branch = git_out("branch", "--show-current")
    if rc == 0:
        rows.append(("git 当前分支", "OK" if branch else "提示", branch or "HEAD 游离"))

    rows.append(
        (
            "Python 版本",
            "OK" if sys.version_info >= (3, 12) else "过低",
            f"{platform.python_version()} ({sys.executable})",
        )
    )

    uv_path = shutil.which("uv")
    uv_version = ""
    if uv_path:
        try:
            proc = subprocess.run(
                ["uv", "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
            uv_version = (proc.stdout or "").strip()
        except (OSError, subprocess.SubprocessError):
            uv_version = "版本探测失败"
    rows.append(
        ("uv 是否存在", "OK" if uv_path else "缺失", uv_path or "PATH 中未找到 uv" + uv_version)
    )
    if uv_path and uv_version:
        rows[-1] = (rows[-1][0], rows[-1][1], f"{uv_path}（{uv_version}）")

    n_dir = node24_dir()
    try:
        node_ver = check_node24()
        rows.append(("Node 24 是否存在及版本", "OK", f"{node_ver}（{n_dir}）"))
    except DevToolError as exc:
        rows.append(("Node 24 是否存在及版本", "异常", str(exc)))

    pnpm_path = pnpm_mjs_path()
    rows.append(
        (
            "pnpm.mjs 是否存在",
            "OK" if pnpm_path.is_file() else "缺失",
            str(pnpm_path),
        )
    )

    try:
        docker_proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        docker_detail = (
            (docker_proc.stdout or "").strip()
            if docker_proc.returncode == 0
            else (docker_proc.stderr or "daemon 不可达").strip()
        )
        rows.append(
            (
                "Docker daemon 是否可达",
                "OK" if docker_proc.returncode == 0 else "不可达",
                docker_detail,
            )
        )
    except (OSError, subprocess.SubprocessError) as exc:
        rows.append(("Docker daemon 是否可达", "不可达", f"{type(exc).__name__}: {exc}"))

    front_nm = FRONTEND_DIR / "node_modules"
    vue_tsc = front_nm / "vue-tsc" / "bin" / "vue-tsc.js"
    nm_kind = (
        "junction"
        if os.path.isjunction(front_nm)
        else (
            "符号链接"
            if os.path.islink(front_nm)
            else ("真实目录" if front_nm.is_dir() else "不存在")
        )
    )
    nm_ok = front_nm.is_dir() and not os.path.isjunction(front_nm) and vue_tsc.is_file()
    rows.append(
        (
            "Frontend/node_modules",
            "OK" if nm_ok else "需关注",
            f"类型={nm_kind}，vue-tsc={'存在' if vue_tsc.is_file() else '缺失'}",
        )
    )
    root_nm = ROOT / "node_modules"
    root_nm_junction = os.path.isjunction(root_nm)
    rows.append(
        (
            "仓库根 node_modules",
            "OK",
            (
                f"isjunction={root_nm_junction}，"
                + (
                    "目录存在且非 junction"
                    if root_nm.is_dir() and not root_nm_junction
                    else "不存在（前端依赖位于 Frontend/node_modules）"
                )
            ),
        )
    )

    wt_rc, wt_out = git_out("worktree", "list")
    rows.append(
        (
            "当前 worktree 列表",
            "OK" if wt_rc == 0 else "查询失败",
            f"共 {len(wt_out.splitlines()) if wt_out else 0} 个（见下方清单）",
        )
    )

    print("\n| 检查项 | 状态 | 详情 |")
    print("|---|---|---|")
    for item, status, detail in rows:
        safe_detail = detail.replace("|", "/").replace("\n", " ")
        print(f"| {item} | {status} | {safe_detail} |")
    print("\nworktree 明细：")
    print(wt_out if wt_rc == 0 else wt_out)
    return 0


def cmd_ruff(_args: argparse.Namespace) -> int:
    return _first_nonzero(_run_ruff_stages())


def cmd_typecheck(_args: argparse.Namespace) -> int:
    vue_tsc = FRONTEND_DIR / "node_modules" / "vue-tsc" / "bin" / "vue-tsc.js"
    if not vue_tsc.is_file():
        print(
            "[typecheck] 缺少 Frontend/node_modules/vue-tsc。"
            "请在 worktree 的 Frontend 下用 Node 24 执行独立安装：\n"
            f'  node "{pnpm_mjs_path()}" install --frozen-lockfile --prefer-offline\n'
            "本命令不会自动安装或修改锁文件。",
            file=sys.stderr,
        )
        return 2
    try:
        version = check_node24()
    except DevToolError as exc:
        print(f"[typecheck] {exc}", file=sys.stderr)
        return 2
    print(f"[typecheck] 使用 Node {version} 执行 vue-tsc --build")
    argv = [
        str(node24_executable()),
        "node_modules/vue-tsc/bin/vue-tsc.js",
        "--build",
    ]
    return _run_streamed(argv, cwd=FRONTEND_DIR, env=build_frontend_env()).returncode


def cmd_lint(_args: argparse.Namespace) -> int:
    results = _run_ruff_stages()
    try:
        version = check_node24()
    except DevToolError as exc:
        print(f"[lint] 前端检查环境异常：{exc}", file=sys.stderr)
        return 2
    print(f"[lint] 前端检查使用 Node {version}")

    frontend_steps: list[tuple[str, list[str], Path]] = [
        (
            "oxlint .",
            [
                str(node24_executable()),
                "node_modules/oxlint/bin/oxlint",
                ".",
            ],
            FRONTEND_DIR / "node_modules" / "oxlint" / "bin" / "oxlint",
        ),
        (
            "eslint .",
            [
                str(node24_executable()),
                "node_modules/eslint/bin/eslint.js",
                ".",
            ],
            FRONTEND_DIR / "node_modules" / "eslint" / "bin" / "eslint.js",
        ),
    ]
    for label, argv, entry_file in frontend_steps:
        if not entry_file.is_file():
            print(f"[lint] 缺少前端工具入口 {entry_file}，返回非零", file=sys.stderr)
            results.append((label, 2))
            continue
        proc = _run_streamed(argv, cwd=FRONTEND_DIR, env=build_frontend_env())
        results.append((label, proc.returncode))

    print("\n[lint] 各阶段汇总：")
    for label, rc in results:
        print(f"  - {label}: rc={rc}")
    return _first_nonzero(results)


def _extra_after_double_dash(raw: list[str]) -> list[str]:
    extra = list(raw)
    if extra[:1] == ["--"]:
        extra = extra[1:]
    return extra


def cmd_test_offline(args: argparse.Namespace) -> int:
    extra = _extra_after_double_dash(args.pytest_args)
    suites = (
        ("ctr-client", BACKEND_DIR / "ctr-client"),
        ("user-client", BACKEND_DIR / "user-client"),
    )
    results: list[tuple[str, int]] = []
    for label, cwd in suites:
        argv = [*UV_RUN_BASE, "pytest", *extra]
        print(f"\n[test-offline] === {label} 无库全量回归 ===", flush=True)
        env = build_offline_env()
        proc = _run_streamed(argv, cwd=cwd, env=env)
        counts = parse_pytest_counts((proc.stdout or "") + "\n" + (proc.stderr or ""))
        print(f"[test-offline] {label} 摘要：{_format_counts(counts)}；退出码={proc.returncode}")
        results.append((label, proc.returncode))
    print("\n[test-offline] 全部套件结果汇总：")
    for label, rc in results:
        print(f"  - {label}: rc={rc}")
    return _first_nonzero(results)


def cmd_test_pg(_args: argparse.Namespace) -> int:
    pg_sandbox = _load_sibling_module("pg_sandbox")
    suites: tuple[tuple[str, Path, list[str]], ...] = (
        ("ctr-client", BACKEND_DIR / "ctr-client", [*UV_RUN_BASE, "pytest"]),
        ("user-client", BACKEND_DIR / "user-client", [*UV_RUN_BASE, "pytest"]),
        (
            "platform",
            BACKEND_DIR / "platform",
            ["uv", "run", "--locked", "--python", "3.13", "--extra", "migrations", "pytest"],
        ),
    )
    failure_codes: list[int] = []
    try:
        with pg_sandbox.PgSandbox() as sandbox:
            dsns = dict(sandbox.dsns)
            short_cid = sandbox.container_id[:12] if sandbox.container_id else ""
            print(
                f"\n[test-pg] 沙箱已拉起：容器 {short_cid}，版本 {sandbox.server_version}，"
                f"库名 {', '.join(sandbox.db_names.values())}"
            )
            for label, cwd, base_argv in suites:
                # 每套前幂等校准序列，防止前序迁移/种子回归造成序列落后撞 PK。
                sandbox.calibrate_sequences()
                print(f"\n[test-pg] === {label} 严格真库回归（要求 0 skipped）===", flush=True)
                env = build_pg_env(dsns)
                proc = _run_streamed(base_argv, cwd=cwd, env=env)
                counts = parse_pytest_counts((proc.stdout or "") + "\n" + (proc.stderr or ""))
                print(f"[test-pg] {label} 摘要：{_format_counts(counts)}；退出码={proc.returncode}")
                failed_total = (counts["failed"] + counts["error"]) if counts is not None else 1
                skipped_total = counts["skipped"] if counts is not None else 1
                if proc.returncode != 0 or failed_total != 0 or skipped_total != 0:
                    failure_codes.append(proc.returncode if proc.returncode != 0 else 1)
    except Exception as exc:
        safe = str(exc)
        if isinstance(exc, pg_sandbox.PgSandboxError):
            print(f"[test-pg] 沙箱或测试执行失败：{safe}", file=sys.stderr)
        else:
            print(
                f"[test-pg] 未预期异常（{type(exc).__name__}）：{safe}",
                file=sys.stderr,
            )
        return 1
    print("\n[test-pg] 真库沙箱已自动销毁并断言不存在。")
    return failure_codes[0] if failure_codes else 0


def cmd_docs_check(_args: argparse.Namespace) -> int:
    steps = [
        [sys.executable, str(ROOT / "Backend" / "scripts" / "generate_contracts.py"), "--check"],
        [sys.executable, str(ROOT / "Backend" / "scripts" / "check_docs_consistency.py")],
    ]
    results: list[tuple[str, int]] = []
    for argv in steps:
        label = Path(argv[1]).name + (" --check" if len(argv) > 2 else "")
        proc = _run_streamed(argv, cwd=ROOT, env=build_base_env())
        results.append((label, proc.returncode))
    return _first_nonzero(results)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="CampusQA 统一跨平台工程入口（标准库实现，退出码原样透传）"
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    for name, help_text, handler in (
        ("doctor", "只读体检本机工具链、Docker 与 worktree 状态", cmd_doctor),
        ("ruff", "运行后端三处 ruff check", cmd_ruff),
        ("typecheck", "使用 Node 24 运行前端 vue-tsc --build", cmd_typecheck),
        ("lint", "运行后端 ruff 与前端 oxlint、eslint", cmd_lint),
        ("test-pg", "自动拉起隔离 PG 沙箱并运行三套严格真库 pytest（0 skipped）", cmd_test_pg),
        ("docs-check", "运行契约生成 --check 与文档一致性只读校验", cmd_docs_check),
    ):
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(handler=handler)

    offline_p = sub.add_parser("test-offline", help="剥除全部测试 DSN 后运行 ctr/user 无库回归")
    offline_p.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        metavar="PYTEST_ARGS",
        help="可选：位于 -- 之后的额外 pytest 参数（默认不加任何路径或 -k 过滤）",
    )
    offline_p.set_defaults(handler=cmd_test_offline)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except DevToolError as exc:
        print(f"[dev] 执行失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
