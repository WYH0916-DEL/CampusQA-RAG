"""安全 worktree 创建与删除工具（纯标准库，防止带 junction 删除误伤根依赖）。

安全红线：
- 创建默认使用独立离线 pnpm install，绝不默认创建 junction。
- 删除前拒绝处理包含任何 junction/symlink 的目标，除非显式 --prune-junction 且唯一链接
  恰好是 `<worktree>/Frontend/node_modules` 的 junction；仅使用 os.rmdir 摘除该链接。
- 绝不使用 shutil.rmtree、os.unlink 或 rm -rf 删除 worktree 或其依赖目录。
- 删除目标必须位于系统临时目录（或显式 --temp-root）之下，且不得等于/覆盖主仓库或兄弟 worktree。
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent


class WorktreeToolError(RuntimeError):
    """worktree 创建或安全检查失败。"""


@dataclass(frozen=True, slots=True)
class LinkInfo:
    """扫描到的目录/文件链接信息。"""

    path: Path
    kind: str
    target: str


def norm_path(path: os.PathLike[str] | str) -> str:
    """归一化路径用于 Windows 不区分大小写的安全比较（不解析内部链接）。"""
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def is_strict_child(child: os.PathLike[str] | str, parent: os.PathLike[str] | str) -> bool:
    """判断 child 是否严格位于 parent 目录内部。"""
    child_norm = norm_path(child)
    parent_norm = norm_path(parent)
    if child_norm == parent_norm:
        return False
    return Path(child_norm).is_relative_to(Path(parent_norm))


def _git(
    args: list[str],
    *,
    runner: Any = None,
    cwd: Path | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    run = runner if runner is not None else subprocess.run
    argv = ["git", "-c", "core.quotePath=false", *args]
    try:
        proc = run(
            argv,
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise WorktreeToolError(f"git 子进程调用失败：{type(exc).__name__}: {exc}") from None
    if check and proc.returncode != 0:
        detail = (proc.stderr or "").strip() or (proc.stdout or "").strip()
        raise WorktreeToolError(f"git 命令失败（退出码 {proc.returncode}）：{detail[-2000:]}")
    return proc


def list_worktree_paths(runner: Any = None) -> list[Path]:
    """解析 `git worktree list --porcelain` 中的全部 worktree 路径（首个为主工作区）。"""
    proc = _git(["worktree", "list", "--porcelain", "-z"], runner=runner)
    if proc.returncode == 0:
        paths = [
            Path(token[len("worktree ") :])
            for token in (proc.stdout or "").split("\0")
            if token.startswith("worktree ")
        ]
        if paths:
            return paths
    fallback = _git(["worktree", "list", "--porcelain"], runner=runner, check=True)
    result: list[Path] = []
    for line in (fallback.stdout or "").splitlines():
        if line.startswith("worktree "):
            raw = line[len("worktree ") :]
            if raw.startswith('"') and raw.endswith('"'):
                raw = raw[1:-1]
            result.append(Path(raw))
    return result


def main_repo_root(runner: Any = None) -> Path:
    """返回主工作区（主仓库根目录）路径。"""
    worktrees = list_worktree_paths(runner=runner)
    if worktrees:
        return Path(os.path.abspath(str(worktrees[0])))
    proc = _git(["rev-parse", "--show-toplevel"], runner=runner, check=True)
    return Path(os.path.abspath((proc.stdout or "").strip()))


def find_links(root: os.PathLike[str] | str) -> list[LinkInfo]:
    """递归找出所有 junction 与 symlink，并剪枝确保绝不进入链接目标内部扫描。

    Windows 上 os.walk(followlinks=False) 仍会进入 junction，因此必须手动从 dirnames 移除。
    """
    root_path = Path(os.path.abspath(str(root)))
    if os.path.isjunction(root_path) or os.path.islink(root_path):
        raise WorktreeToolError(f"目标目录本身是链接，拒绝扫描处理：{root_path}")

    found: list[LinkInfo] = []
    for current, dirnames, filenames in os.walk(root_path, followlinks=False):
        kept_dirs: list[str] = []
        for name in dirnames:
            full = Path(current) / name
            is_junction = os.path.isjunction(full)
            is_symlink = os.path.islink(full)
            if is_junction or is_symlink:
                found.append(
                    LinkInfo(
                        path=full,
                        kind="junction" if is_junction else "symlink",
                        target=os.path.realpath(full),
                    )
                )
            else:
                kept_dirs.append(name)
        dirnames[:] = kept_dirs

        for name in filenames:
            full = Path(current) / name
            if os.path.islink(full) or os.path.isjunction(full):
                found.append(
                    LinkInfo(
                        path=full,
                        kind="junction" if os.path.isjunction(full) else "symlink",
                        target=os.path.realpath(full),
                    )
                )
    found.sort(key=lambda item: norm_path(item.path))
    return found


def assert_safe_remove_target(
    target: os.PathLike[str] | str,
    *,
    temp_root: os.PathLike[str] | str | None = None,
    repo_root: os.PathLike[str] | str | None = None,
    worktree_paths: list[Path] | None = None,
    runner: Any = None,
) -> Path:
    """删除前路径红线断言：临时目录之下、非仓库根、不与其它 worktree 重叠。"""
    target_path = Path(os.path.abspath(str(target)))
    allowed_base = Path(
        os.path.abspath(str(temp_root if temp_root is not None else tempfile.gettempdir()))
    )
    real_target = Path(os.path.realpath(target_path))
    real_base = Path(os.path.realpath(allowed_base))

    if os.path.isjunction(target_path) or os.path.islink(target_path):
        raise WorktreeToolError(f"待删目标本身是链接，拒绝处理：{target_path}")
    if not is_strict_child(target_path, allowed_base) or not is_strict_child(
        real_target, real_base
    ):
        raise WorktreeToolError(
            f"待删路径必须严格位于临时目录之下（{allowed_base}），实际为：{target_path}"
        )

    main_root = (
        Path(os.path.abspath(str(repo_root)))
        if repo_root is not None
        else main_repo_root(runner=runner)
    )
    worktrees = worktree_paths if worktree_paths is not None else list_worktree_paths(runner=runner)
    main_from_list = worktrees[0] if worktrees else main_root

    for forbidden_root in {main_root, Path(main_from_list)}:
        for candidate in (target_path, real_target):
            forbidden_abs = Path(os.path.abspath(str(forbidden_root)))
            if norm_path(candidate) == norm_path(forbidden_abs) or is_strict_child(
                forbidden_abs, candidate
            ):
                raise WorktreeToolError(
                    f"待删路径等于主仓库根或为主仓库根的父目录，拒绝删除：{candidate}"
                )

    target_norm = norm_path(target_path)
    for wt in worktrees:
        wt_norm = norm_path(wt)
        if wt_norm == target_norm:
            continue
        wt_abs = Path(os.path.abspath(str(wt)))
        if is_strict_child(wt_abs, target_path) or is_strict_child(target_path, wt_abs):
            raise WorktreeToolError(f"待删路径与其它 worktree 存在包含/重叠关系，拒绝删除：{wt}")
    return target_path


def validate_prunable_links(
    links: list[LinkInfo], worktree: os.PathLike[str] | str
) -> list[LinkInfo]:
    """校验链接列表：空列表直接通过；非空时仅允许唯一指定 junction。"""
    if not links:
        return []
    wt_abs = Path(os.path.abspath(str(worktree)))
    expected = wt_abs / "Frontend" / "node_modules"
    expected_norm = norm_path(expected)
    for link in links:
        if norm_path(link.path) != expected_norm or link.kind != "junction":
            raise WorktreeToolError(
                "拒绝处理非 Frontend/node_modules 的链接（或非 junction 链接）："
                f"{link.path} -> {link.target}（类型 {link.kind}）"
            )
    return links


def prune_frontend_junction(link: os.PathLike[str] | str, worktree: os.PathLike[str] | str) -> Path:
    """仅用 os.rmdir 摘除指定 junction，并核实原目标目录仍完好存在。"""
    link_path = Path(os.path.abspath(str(link)))
    expected = Path(os.path.abspath(str(worktree))) / "Frontend" / "node_modules"
    if norm_path(link_path) != norm_path(expected):
        raise WorktreeToolError(f"仅允许摘除 {expected}，拒绝处理：{link_path}")
    if not os.path.isjunction(link_path):
        raise WorktreeToolError(f"目标不是 junction，拒绝摘除：{link_path}")

    original_target = Path(os.path.realpath(link_path))
    os.rmdir(link_path)
    if os.path.lexists(link_path):
        raise WorktreeToolError(f"junction 摘除后路径仍存在：{link_path}")
    if not os.path.isdir(original_target):
        raise WorktreeToolError(f"摘除 junction 后原目标目录不再完好：{original_target}")
    return original_target


def remove_worktree(
    path: os.PathLike[str] | str,
    *,
    prune_junction: bool = False,
    temp_root: os.PathLike[str] | str | None = None,
    repo_root: os.PathLike[str] | str | None = None,
    runner: Any = None,
) -> int:
    """安全删除 worktree：先查链接与路径红线，再调 git worktree remove（必要时 --force）。"""
    raw_target = Path(os.path.abspath(str(path)))
    if not raw_target.is_dir():
        raise WorktreeToolError(f"待删除的 worktree 目录不存在或不是目录：{raw_target}")

    target = assert_safe_remove_target(
        raw_target,
        temp_root=temp_root,
        repo_root=repo_root,
        runner=runner,
    )

    links = find_links(target)
    if links and not prune_junction:
        detail = "\n".join(f"  - [{item.kind}] {item.path} -> 目标 {item.target}" for item in links)
        raise WorktreeToolError(
            "检测到 worktree 内存在链接，默认拒绝删除（未调用 git worktree remove）：\n"
            f"{detail}\n"
            "如确认仅需摘除 Frontend/node_modules 这一处 junction，请显式追加 --prune-junction。"
        )

    if links:
        validate_prunable_links(links, target)
        for item in links:
            preserved = prune_frontend_junction(item.path, target)
            print(
                f"[worktree_tool] 已用 os.rmdir 摘除 junction：{item.path}；"
                f"原目标目录保持完好：{preserved}"
            )

    remaining = find_links(target)
    if remaining:
        raise WorktreeToolError(
            "摘除后复检仍发现链接，拒绝继续删除：" + ", ".join(str(x.path) for x in remaining)
        )

    proc = _git(["worktree", "remove", str(target)], runner=runner, check=False)
    if proc.returncode == 0:
        print(f"[worktree_tool] 已删除 worktree：{target}")
        return 0

    reason = (proc.stderr or "").strip() or (proc.stdout or "").strip()
    print(f"[worktree_tool] git worktree remove 初次失败原因：{reason}", file=sys.stderr)
    if not os.path.lexists(target):
        raise WorktreeToolError(f"git worktree remove 返回非零但目录已不存在，请人工核查：{reason}")
    if find_links(target):
        raise WorktreeToolError("初次失败后复检发现链接，拒绝执行 --force。")

    lowered = reason.lower()
    if "untracked" in lowered or "modified" in lowered:
        forced = _git(
            ["worktree", "remove", "--force", str(target)],
            runner=runner,
            check=False,
        )
        if forced.returncode != 0:
            detail = (forced.stderr or forced.stdout or "").strip()
            raise WorktreeToolError(f"git worktree remove --force 仍失败：{detail[-2000:]}")
        print(f"[worktree_tool] 已确认无链接后用 --force 删除：{target}")
        return 0

    raise WorktreeToolError(
        f"git worktree remove 因非缓存类原因被拒绝，已停止且不执行目录强删：{reason}"
    )


def _load_sibling_module(name: str) -> ModuleType:
    """按文件路径加载同目录工具模块，避免依赖当前工作目录或包名冲突。"""
    cache_key = f"campusqa_script_{name}"
    cached = sys.modules.get(cache_key)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(cache_key, SCRIPT_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise WorktreeToolError(f"无法加载工具模块：{name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[cache_key] = module
    spec.loader.exec_module(module)
    return module


def _validate_token(value: str, label: str) -> str:
    if not value or value.startswith("-"):
        raise WorktreeToolError(f"{label} 不能为空且不能以 '-' 开头：{value!r}")
    return value


def create_worktree(
    name: str,
    branch: str,
    *,
    base: str = "origin/main",
    deps: str = "standalone",
    temp_root: os.PathLike[str] | str | None = None,
    repo_root: os.PathLike[str] | str | None = None,
    runner: Any = None,
    environ: dict[str, str] | None = None,
) -> Path:
    """创建 worktree 并按指定方式准备前端依赖（默认独立离线安装）。"""
    _validate_token(branch, "分支名")
    _validate_token(base, "基线 ref")
    if deps not in {"standalone", "junction", "none"}:
        raise WorktreeToolError(f"非法依赖模式：{deps}")
    if not name or name in {".", ".."} or Path(name).name != name or name.startswith("-"):
        raise WorktreeToolError(f"--name 必须是纯目录名（不含路径分隔符）：{name!r}")

    base_dir = Path(
        os.path.abspath(str(temp_root if temp_root is not None else tempfile.gettempdir()))
    )
    target = base_dir / name
    if os.path.lexists(target):
        raise WorktreeToolError(f"目标目录已存在，拒绝覆盖：{target}")

    main_root = (
        Path(os.path.abspath(str(repo_root)))
        if repo_root is not None
        else main_repo_root(runner=runner)
    )
    existing = list_worktree_paths(runner=runner)
    target_norm = norm_path(target)
    for wt in existing:
        if norm_path(wt) == target_norm:
            raise WorktreeToolError(f"目标路径已是已登记 worktree：{target}")

    print(f"[worktree_tool] 执行 git fetch origin（仓库 {main_root}）")
    _git(["fetch", "origin"], runner=runner, cwd=main_root, check=True)
    add_proc = _git(
        ["worktree", "add", str(target), "-b", branch, base],
        runner=runner,
        cwd=main_root,
        check=True,
    )
    if (add_proc.stdout or "").strip():
        print(add_proc.stdout.strip())

    if deps == "none":
        print(f"[worktree_tool] 已创建 worktree（不装前端依赖）：{target}")
        return target

    if deps == "standalone":
        dev = _load_sibling_module("dev")
        version = dev.check_node24(environ=environ)
        node_bin = dev.node24_executable(environ)
        pnpm_mjs = dev.pnpm_mjs_path(environ)
        if not pnpm_mjs.is_file():
            raise WorktreeToolError(f"pnpm.mjs 不存在：{pnpm_mjs}")
        env = dev.build_frontend_env(environ)
        frontend_dir = target / "Frontend"
        print(f"[worktree_tool] 使用 Node {version} 执行独立离线 pnpm install：{frontend_dir}")
        proc = subprocess.run(
            [
                str(node_bin),
                str(pnpm_mjs),
                "install",
                "--frozen-lockfile",
                "--prefer-offline",
            ],
            cwd=str(frontend_dir),
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise WorktreeToolError(
                f"独立前端依赖安装失败（退出码 {proc.returncode}），worktree 保留待排查：{target}"
            )
        node_modules = frontend_dir / "node_modules"
        if (
            not node_modules.is_dir()
            or os.path.isjunction(node_modules)
            or os.path.islink(node_modules)
        ):
            raise WorktreeToolError(f"独立安装后 node_modules 不是独立真实目录：{node_modules}")
        print(f"[worktree_tool] 独立真实 node_modules 已就绪：{node_modules}")
        return target

    # 仅显式 --deps junction 才走这里：严禁 MSYS_NO_PATHCONV=1 搭配 cmd //c。
    target_nm = main_root / "Frontend" / "node_modules"
    if not target_nm.is_dir() or os.path.isjunction(target_nm) or os.path.islink(target_nm):
        raise WorktreeToolError(
            f"根 Frontend/node_modules 不存在或本身是链接，拒绝建立 junction：{target_nm}"
        )
    link = target / "Frontend" / "node_modules"
    if os.path.lexists(link):
        raise WorktreeToolError(f"链接路径已存在，拒绝覆盖：{link}")
    print(f"[worktree_tool] 显式 --deps junction：{link} -> {target_nm}")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target_nm)], check=True)
    assert os.path.isjunction(link), f"mklink 后未检测到 junction：{link}"
    return target


def _configure_console_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="安全 worktree 与隔离前端依赖工具（防 junction 误删根 node_modules）"
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)

    create_p = sub.add_parser("create", help="创建 worktree 并准备前端依赖")
    create_p.add_argument("--name", required=True, help="位于临时目录下的目录名")
    create_p.add_argument("--branch", required=True, help="新建分支名")
    create_p.add_argument("--base", default="origin/main", help="基线 ref，默认 origin/main")
    create_p.add_argument(
        "--deps",
        choices=["standalone", "junction", "none"],
        default="standalone",
        help="前端依赖方式，默认 standalone 独立离线安装",
    )
    create_p.add_argument(
        "--temp-root",
        default=None,
        help="可选：覆盖 worktree 父级临时目录（默认系统临时目录）",
    )

    remove_p = sub.add_parser("remove", help="安全删除 worktree（默认拒绝任何含链接目录）")
    remove_p.add_argument("path", help="要删除的 worktree 路径")
    remove_p.add_argument(
        "--prune-junction",
        action="store_true",
        help="仅允许先用 os.rmdir 摘除 Frontend/node_modules junction 后再删除",
    )
    remove_p.add_argument(
        "--temp-root",
        default=None,
        help="可选：用户显式指定的临时父目录（默认系统临时目录）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_console_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.subcommand == "create":
            create_worktree(
                args.name,
                args.branch,
                base=args.base,
                deps=args.deps,
                temp_root=args.temp_root,
            )
            return 0
        if args.subcommand == "remove":
            return remove_worktree(
                args.path,
                prune_junction=args.prune_junction,
                temp_root=args.temp_root,
            )
    except WorktreeToolError as exc:
        print(f"[worktree_tool] 拒绝/失败：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        safe = re.sub(r"\s+", " ", f"{type(exc).__name__}: {exc}")
        print(f"[worktree_tool] 异常中止：{safe}", file=sys.stderr)
        return 1
    parser.error(f"未知子命令：{args.subcommand}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
