"""scripts/dev.py、worktree_tool.py、pg_sandbox.py 的无 Docker 纯单元测试。

全部文件系统测试只在 pytest tmp_path 内闭环，junction 用例在 finally 中用 os.rmdir 清理；
git / docker / uv 调用均通过 fake runner 注入，绝不触碰真实仓库 worktree 或真实容器。
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from urllib.parse import urlsplit

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1]
_REAL_SUBPROCESS_RUN = subprocess.run


def _load_script(name: str) -> ModuleType:
    full_name = f"campusqa_unit_{name}"
    spec = importlib.util.spec_from_file_location(full_name, SCRIPTS_DIR / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载脚本 {name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    spec.loader.exec_module(module)
    return module


dev = _load_script("dev")
wt = _load_script("worktree_tool")
pgs = _load_script("pg_sandbox")

FAKE_CID = "a" * 64


def _completed(
    argv: list[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(argv, returncode=returncode, stdout=stdout, stderr=stderr)


def _make_junction(link: Path, target: Path) -> None:
    _REAL_SUBPROCESS_RUN(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        check=True,
        capture_output=True,
    )


def _remove_junction_if_present(link: Path) -> None:
    if os.path.lexists(link) and os.path.isjunction(link):
        os.rmdir(link)


# ---------------------------------------------------------------------------
# dev.py 环境构造函数与 Node 版本检查
# ---------------------------------------------------------------------------


def test_build_backend_env_removes_uv_index_and_keeps_inputs_untouched() -> None:
    source = {"UV_DEFAULT_INDEX": "https://mirror.example", "KEEP_ME": "1"}
    snapshot = dict(os.environ)
    result = dev.build_backend_env(source)

    assert "UV_DEFAULT_INDEX" not in result
    assert result["PYTHONIOENCODING"] == "utf-8"
    assert result["KEEP_ME"] == "1"
    assert source == {"UV_DEFAULT_INDEX": "https://mirror.example", "KEEP_ME": "1"}
    assert dict(os.environ) == snapshot


def test_build_offline_env_strips_all_dsn_and_require_flags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in dev.DSN_ENV_NAMES:
        monkeypatch.setenv(name, f"postgresql://fake:{name}@127.0.0.1:5432/test_fake")
    monkeypatch.setenv("CAMPUSQA_REQUIRE_DB_TESTS", "1")
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake:prod@127.0.0.1:5432/prod")
    monkeypatch.setenv(
        "CAMPUSQA_MIGRATION_DATABASE_URL",
        "postgresql://fake:mig@127.0.0.1:5432/prod",
    )
    monkeypatch.setenv("UV_DEFAULT_INDEX", "https://mirror.example")

    result = dev.build_offline_env()
    for name in dev.OFFLINE_STRIP_ENV_NAMES:
        assert name not in result
    assert len(dev.DSN_ENV_NAMES) == 8
    assert len(set(dev.DSN_ENV_NAMES)) == 8
    assert set(dev.DSN_ENV_NAMES) == set(pgs.DSN_ENV_NAMES)
    assert result["PYTHONIOENCODING"] == "utf-8"

    # 不污染父进程 os.environ。
    assert os.environ["CAMPUSQA_REQUIRE_DB_TESTS"] == "1"
    assert os.environ["UV_DEFAULT_INDEX"] == "https://mirror.example"


def test_build_offline_env_removes_case_variant_uv_key() -> None:
    source = {"uv_default_index": "https://mirror.example", "Path": r"C:\tools"}
    result = dev.build_offline_env(source)
    assert all(k.upper() != "UV_DEFAULT_INDEX" for k in result)
    assert result["Path"] == r"C:\tools"


def test_build_frontend_env_prepends_node24_and_dedupes_path() -> None:
    n_dir = str(dev.DEFAULT_NODE24_DIR)
    source = {
        "Path": f"{n_dir};D:\\other" if os.name == "nt" else f"{n_dir}:/other",
        "UV_DEFAULT_INDEX": "bad",
    }
    result = dev.build_frontend_env(source)
    keys = [k for k in result if k.upper() == "PATH"]
    assert len(keys) == 1
    parts = result[keys[0]].split(os.pathsep)
    assert parts[0] == n_dir
    assert parts.count(n_dir) == 1
    assert "UV_DEFAULT_INDEX" not in result
    assert source["Path"].endswith("other")


def test_build_pg_env_injects_8_dsns_and_strips_prod_and_uv() -> None:
    db_names = pgs.generate_database_names("12345678")
    dsns = pgs.build_dsn_map(55432, db_names, "migpw", "apppw")
    source = {
        "UV_DEFAULT_INDEX": "https://mirror.example",
        "DATABASE_URL": "postgresql://prod",
        "CAMPUSQA_MIGRATION_DATABASE_URL": "postgresql://prod-mig",
        "CAMPUSQA_REQUIRE_DB_TESTS": "0",
    }
    result = dev.build_pg_env(dsns, source)

    for name in dev.DSN_ENV_NAMES:
        assert result[name] == dsns[name]
    assert result["CAMPUSQA_REQUIRE_DB_TESTS"] == "1"
    assert result["PYTHONIOENCODING"] == "utf-8"
    assert "DATABASE_URL" not in result
    assert "CAMPUSQA_MIGRATION_DATABASE_URL" not in result
    assert "UV_DEFAULT_INDEX" not in result
    assert source["DATABASE_URL"] == "postgresql://prod"


def test_parse_pytest_counts_handles_mixed_and_clean_summaries() -> None:
    clean = dev.parse_pytest_counts("....\n300 passed in 45.12s\n")
    assert clean == {"passed": 300, "skipped": 0, "failed": 0, "error": 0}
    mixed = dev.parse_pytest_counts("1 failed, 682 passed, 90 skipped, 2 warnings in 10s\n")
    assert mixed is not None
    assert mixed["passed"] == 682 and mixed["skipped"] == 90 and mixed["failed"] == 1
    err = dev.parse_pytest_counts("1 error, 2 passed in 1.2s\n")
    assert err is not None and err["error"] == 1
    assert dev.parse_pytest_counts("no summary here") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [("v24.22.3\n", "v24.22.3"), ("24.15.0", "v24.15.0")],
)
def test_validate_node24_version_accepts_24(text: str, expected: str) -> None:
    assert dev.validate_node24_version(text) == expected


@pytest.mark.parametrize("text", ["v20.0.0", "v22.18.0", "v25.0.0", "garbage"])
def test_validate_node24_version_rejects_non_24(text: str) -> None:
    with pytest.raises(dev.DevToolError, match="24"):
        dev.validate_node24_version(text)


def test_check_node24_with_fake_runner_and_env_override() -> None:
    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        assert isinstance(argv, list)
        env = kwargs.get("env")
        assert isinstance(env, dict)
        seen.append((argv, env))
        return _completed(argv, stdout="v24.22.3\n")

    custom_dir = r"C:\custom-node24"
    version = dev.check_node24({"CAMPUSQA_NODE24_DIR": custom_dir}, runner=fake_run)
    assert version == "v24.22.3"
    assert seen[0][0] == [str(Path(custom_dir) / "node.exe"), "--version"]
    assert "UV_DEFAULT_INDEX" not in seen[0][1]

    def bad_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return _completed(list(argv), stdout="v20.0.0\n")

    with pytest.raises(dev.DevToolError, match="20.0.0"):
        dev.check_node24({"CAMPUSQA_NODE24_DIR": custom_dir}, runner=bad_runner)


def test_check_node24_default_uses_monkeypatched_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return _completed(argv, stdout="v24.22.3\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert dev.check_node24() == "v24.22.3"


def test_check_node24_wraps_oserror_in_chinese_error() -> None:
    def broken_runner(argv: list[str], **kwargs: object) -> object:
        raise OSError("file not found")

    with pytest.raises(dev.DevToolError, match="CAMPUSQA_NODE24_DIR"):
        dev.check_node24(runner=broken_runner)


# ---------------------------------------------------------------------------
# worktree_tool.py 链接检测、拒绝删除与安全红线
# ---------------------------------------------------------------------------


class FakeWorktreeGitRunner:
    """只模拟 git worktree list / remove，绝不调用真实 git。"""

    def __init__(self, paths: list[Path], *, dirty_first: bool = False) -> None:
        self.paths = paths
        self.dirty_first = dirty_first
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        args = list(argv)
        if "worktree" in args:
            idx = args.index("worktree")
            sub = args[idx + 1 :]
            if sub and sub[0] == "list":
                text = "".join(f"worktree {p.as_posix()}\0HEAD deadbeef\0\0" for p in self.paths)
                return _completed(list(argv), stdout=text)
            if sub and sub[0] == "remove" and "--force" not in sub:
                if self.dirty_first:
                    self.dirty_first = False
                    return _completed(
                        list(argv),
                        returncode=128,
                        stderr=(
                            "fatal: contains modified or untracked files, use --force to delete it"
                        ),
                    )
                if self.dirty_first is False and "not-a-worktree" in sub:
                    return _completed(
                        list(argv), returncode=128, stderr="fatal: not a working tree"
                    )
        return _completed(list(argv), returncode=0, stdout="")


def test_find_links_prunes_junction_without_entering_target(tmp_path: Path) -> None:
    outside = tmp_path / "outside_target"
    outside.mkdir()
    (outside / "sentinel.txt").write_text("ok", encoding="utf-8")
    # 建立指向自身的循环 junction：若不剪枝会无限递归。
    loop = outside / "loop"
    wt_dir = tmp_path / "wt"
    link_dir = wt_dir / "sub"
    link_dir.mkdir(parents=True)
    link = wt_dir / "Frontend" / "node_modules"
    link.parent.mkdir()
    _make_junction(link, outside)
    _make_junction(loop, outside)
    try:
        links = wt.find_links(wt_dir)
        assert len(links) == 1
        assert links[0].path == link
        assert links[0].kind == "junction"
        assert Path(links[0].target) == outside.resolve()
    finally:
        _remove_junction_if_present(link)
        _remove_junction_if_present(loop)
    assert (outside / "sentinel.txt").read_text(encoding="utf-8") == "ok"


def test_remove_without_prune_flag_refuses_and_never_calls_git_remove(tmp_path: Path) -> None:
    main_repo = tmp_path / "main_repo"
    target_nm = tmp_path / "root_node_modules_sim"
    target_nm.mkdir()
    (target_nm / "keep.txt").write_text("根依赖完好", encoding="utf-8")
    wt_dir = tmp_path / "wt-refuse"
    link = wt_dir / "Frontend" / "node_modules"
    link.parent.mkdir(parents=True)
    _make_junction(link, target_nm)
    runner = FakeWorktreeGitRunner([main_repo, wt_dir])
    try:
        with pytest.raises(wt.WorktreeToolError) as excinfo:
            wt.remove_worktree(
                wt_dir,
                prune_junction=False,
                temp_root=tmp_path,
                repo_root=main_repo,
                runner=runner,
            )
        message = str(excinfo.value)
        assert str(link) in message
        assert str(target_nm) in message
        assert os.path.isjunction(link)
        assert (target_nm / "keep.txt").read_text(encoding="utf-8") == "根依赖完好"
        remove_calls = [c for c in runner.calls if "remove" in c[c.index("worktree") + 1 :]]
        assert remove_calls == []
    finally:
        _remove_junction_if_present(link)


def test_prune_junction_refuses_extra_links_before_pruning_any(tmp_path: Path) -> None:
    main_repo = tmp_path / "main_repo"
    target_a = tmp_path / "target_a"
    target_b = tmp_path / "target_b"
    target_a.mkdir()
    target_b.mkdir()
    (target_a / "a.txt").write_text("A", encoding="utf-8")
    wt_dir = tmp_path / "wt-two-links"
    link_a = wt_dir / "Frontend" / "node_modules"
    link_a.parent.mkdir(parents=True)
    link_b = wt_dir / "other_link"
    _make_junction(link_a, target_a)
    _make_junction(link_b, target_b)
    runner = FakeWorktreeGitRunner([main_repo, wt_dir])
    try:
        with pytest.raises(wt.WorktreeToolError, match="other_link"):
            wt.remove_worktree(
                wt_dir,
                prune_junction=True,
                temp_root=tmp_path,
                repo_root=main_repo,
                runner=runner,
            )
        # 预检失败时连合法的 Frontend/node_modules 也不应被提前摘除。
        assert os.path.isjunction(link_a)
        assert os.path.isjunction(link_b)
        assert (target_a / "a.txt").read_text(encoding="utf-8") == "A"
    finally:
        _remove_junction_if_present(link_a)
        _remove_junction_if_present(link_b)


def test_remove_with_prune_junction_preserves_target_and_handles_untracked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    main_repo = tmp_path / "main_repo"
    target_nm = tmp_path / "root_node_modules_sim"
    target_nm.mkdir()
    (target_nm / "important.txt").write_text("不可丢失", encoding="utf-8")

    wt_dir = tmp_path / "wt-prune-ok"
    link = wt_dir / "Frontend" / "node_modules"
    link.parent.mkdir(parents=True)
    (wt_dir / ".venv").mkdir()
    (wt_dir / ".venv" / "pyvenv.cfg").write_text("home = fake", encoding="utf-8")
    _make_junction(link, target_nm)

    runner = FakeWorktreeGitRunner([main_repo, wt_dir], dirty_first=True)
    rmdir_calls: list[Path] = []
    real_rmdir = os.rmdir

    def spy_rmdir(path: os.PathLike[str] | str) -> None:
        rmdir_calls.append(Path(path))
        real_rmdir(path)

    def forbidden_rmtree(*args: object, **kwargs: object) -> None:
        raise AssertionError("安全删除流程绝不允许调用 shutil.rmtree")

    monkeypatch.setattr(os, "rmdir", spy_rmdir)
    monkeypatch.setattr(shutil, "rmtree", forbidden_rmtree)

    try:
        rc = wt.remove_worktree(
            wt_dir,
            prune_junction=True,
            temp_root=tmp_path,
            repo_root=main_repo,
            runner=runner,
        )
        assert rc == 0
        assert not os.path.lexists(link)
        assert target_nm.is_dir()
        assert (target_nm / "important.txt").read_text(encoding="utf-8") == "不可丢失"
        assert rmdir_calls == [link]

        git_subcommands = [c[c.index("worktree") + 1 :] for c in runner.calls if "worktree" in c]
        remove_subs = [sub for sub in git_subcommands if sub and sub[0] == "remove"]
        assert len(remove_subs) == 2
        assert "--force" not in remove_subs[0]
        assert "--force" in remove_subs[1]
    finally:
        _remove_junction_if_present(link)


def test_remove_refuses_non_cache_git_failure_without_force(tmp_path: Path) -> None:
    main_repo = tmp_path / "main_repo"
    not_a_worktree = tmp_path / "not-a-worktree"
    not_a_worktree.mkdir()
    (not_a_worktree / "keep.txt").write_text("keep", encoding="utf-8")

    class NotWorktreeRunner:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []

        def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            self.calls.append(list(argv))
            if "list" in argv:
                text = f"worktree {main_repo.as_posix()}\0"
                return _completed(argv, stdout=text)
            if "remove" in argv:
                return _completed(argv, returncode=128, stderr="fatal: not a working tree")
            return _completed(argv)

    runner = NotWorktreeRunner()
    with pytest.raises(wt.WorktreeToolError, match="非缓存类原因"):
        wt.remove_worktree(
            not_a_worktree,
            temp_root=tmp_path,
            repo_root=main_repo,
            runner=runner,
        )
    assert not any("--force" in c for c in runner.calls)
    assert (not_a_worktree / "keep.txt").is_file()


def test_assert_safe_remove_target_red_lines(tmp_path: Path) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    with pytest.raises(wt.WorktreeToolError, match="临时目录"):
        wt.assert_safe_remove_target(outside, temp_root=allowed, worktree_paths=[])

    same_as_repo = allowed / "repo"
    same_as_repo.mkdir()
    with pytest.raises(wt.WorktreeToolError, match="主仓库根"):
        wt.assert_safe_remove_target(
            same_as_repo,
            temp_root=allowed,
            repo_root=same_as_repo,
            worktree_paths=[],
        )

    parent_with_sibling = allowed / "parent"
    sibling = parent_with_sibling / "sibling-wt"
    sibling.mkdir(parents=True)
    with pytest.raises(wt.WorktreeToolError, match="重叠|包含"):
        wt.assert_safe_remove_target(
            parent_with_sibling,
            temp_root=allowed,
            repo_root=allowed / "main",
            worktree_paths=[allowed / "main", sibling],
        )


# ---------------------------------------------------------------------------
# pg_sandbox.py 脱敏、库名/DSN 生成与 fake runner 生命周期
# ---------------------------------------------------------------------------


def test_redact_secrets_masks_all_passwords_and_handles_empty() -> None:
    p1, p2, p3 = "boot-pw-abc123", "mig-pw-def456", "app-pw-ghi789"
    raw = f"connect failed pw={p1} url=postgresql://u:{p2}@host/db {p3} and {p1}"
    masked = pgs.redact_secrets(raw, [p1, p2, p3, "", ""])
    for pw in (p1, p2, p3):
        assert pw not in masked
    assert "***" in masked
    assert pgs.redact_secrets("plain text", ["", ""]) == "plain text"


def test_redact_secrets_masks_url_encoded_password() -> None:
    password = "p@ss/word"
    raw = "postgresql://u:p%40ss%2Fword@127.0.0.1:5432/test_x"
    masked = pgs.redact_secrets(raw, [password])
    assert "p%40ss%2Fword" not in masked and password not in masked
    assert "***" in masked


def test_generate_database_names_and_passwords_unique() -> None:
    names = pgs.generate_database_names()
    assert set(names) == {"ctr", "mig", "usr", "auth"}
    values = list(names.values())
    assert len(set(values)) == 4
    assert all(v.startswith("test_") for v in values)

    fixed = pgs.generate_database_names("ABCDEF12")
    assert len(set(fixed.values())) == 4
    with pytest.raises(ValueError):
        pgs.generate_database_names("bad")

    passwords = pgs.generate_passwords()
    assert len(set(passwords)) == 3
    assert all(len(pw) == 48 for pw in passwords)


def test_build_dsn_map_accounts_and_database_isolation() -> None:
    names = pgs.generate_database_names("cafebabe")
    dsns = pgs.build_dsn_map(55123, names, "migpw-1", "apppw-2")
    assert len(dsns) == 8 and set(dsns) == set(pgs.DSN_ENV_NAMES)

    databases: set[str] = set()
    for _, mig_key, app_key in pgs.DSN_SUITE_LAYOUT:
        mig_url = urlsplit(dsns[mig_key])
        app_url = urlsplit(dsns[app_key])
        assert mig_url.username == "campusqa_migrate"
        assert app_url.username == "campusqa_app"
        assert mig_url.port == app_url.port == 55123
        assert mig_url.hostname == app_url.hostname == "127.0.0.1"
        assert mig_url.path == app_url.path
        databases.add(mig_url.path.lstrip("/"))
    assert len(databases) == 4

    placeholders = pgs.build_placeholder_dsn_map(55123, names)
    assert len(placeholders) == 8
    assert all(":***@" in value for value in placeholders.values())
    assert "migpw-1" not in json.dumps(placeholders)
    assert "apppw-2" not in json.dumps(placeholders)


def test_build_sandbox_env_strips_globals_without_mutating_input() -> None:
    names = pgs.generate_database_names()
    dsns = pgs.build_dsn_map(55123, names, "migpw", "apppw")
    base = {
        "DATABASE_URL": "postgresql://prod",
        "CAMPUSQA_MIGRATION_DATABASE_URL": "postgresql://prod-mig",
        "UV_DEFAULT_INDEX": "https://mirror",
        "CAMPUSQA_REQUIRE_DB_TESTS": "0",
    }
    env = pgs.build_sandbox_env(dsns, base)
    for key in pgs.DSN_ENV_NAMES:
        assert env[key] == dsns[key]
    assert env["CAMPUSQA_REQUIRE_DB_TESTS"] == "1"
    assert "DATABASE_URL" not in env
    assert "CAMPUSQA_MIGRATION_DATABASE_URL" not in env
    assert "UV_DEFAULT_INDEX" not in env
    assert base["DATABASE_URL"] == "postgresql://prod"

    alembic_env = pgs.alembic_subprocess_env(dsns["A08_CTR_DATABASE_URL"], base)
    assert alembic_env["CAMPUSQA_MIGRATION_DATABASE_URL"] == dsns["A08_CTR_DATABASE_URL"]
    assert "DATABASE_URL" not in alembic_env
    assert "UV_DEFAULT_INDEX" not in alembic_env


def test_parse_published_port_variants() -> None:
    assert pgs.parse_published_port("127.0.0.1:55123\n") == 55123
    assert pgs.parse_published_port("0.0.0.0:55123\n127.0.0.1:55124\n") == 55124
    with pytest.raises(pgs.PgSandboxError):
        pgs.parse_published_port("")


class FakeSandboxDockerRunner:
    """模拟 docker/uv 命令响应，覆盖完整沙箱启动、迁移、校准、自检与销毁。"""

    def __init__(self) -> None:
        self.container_exists = False
        self.calls: list[list[str]] = []
        self.rm_calls: list[list[str]] = []
        self.uv_envs: list[dict[str, str]] = []
        self.fail_alembic = False
        self.leak_password = ""
        self.log_text = "normal container log\n"
        self.sql_calls: list[str] = []

    def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        env = kwargs.get("env")
        if argv[0] == "uv":
            if isinstance(env, dict):
                self.uv_envs.append(dict(env))
            if "upgrade" in argv:
                if self.fail_alembic:
                    return _completed(
                        argv,
                        returncode=1,
                        stderr=f"migration failed: password={self.leak_password}",
                    )
                return _completed(argv, stdout="upgrade ok\n")
            if "heads" in argv:
                return _completed(argv, stdout="0011_rag_configs (head)\n")
            return _completed(argv)

        assert argv[0] == "docker", f"非预期子进程：{argv}"
        cmd = argv[1]
        if cmd == "image":
            return _completed(argv, stdout="[]")
        if cmd == "run":
            self.container_exists = True
            return _completed(argv, stdout=f"{FAKE_CID}\n")
        if cmd == "port":
            return _completed(argv, stdout="127.0.0.1:55678\n")
        if cmd == "logs":
            return _completed(argv, stdout=self.log_text, stderr="")
        if cmd == "ps":
            out = f"{FAKE_CID}\n" if self.container_exists else ""
            return _completed(argv, stdout=out)
        if cmd == "container":
            rc = 0 if self.container_exists else 1
            return _completed(argv, returncode=rc, stderr="no such container" if rc else "")
        if cmd == "inspect":
            if self.container_exists:
                return _completed(argv, stdout="running\n")
            return _completed(argv, returncode=1, stderr="no such container")
        if cmd == "rm":
            self.rm_calls.append(list(argv))
            self.container_exists = False
            return _completed(argv, stdout=FAKE_CID)
        if cmd == "exec":
            sql = argv[-1]
            self.sql_calls.append(sql)
            if "pg_roles" in sql:
                return _completed(argv, stdout="campusqa_app\ncampusqa_migrate\n")
            if "SHOW server_version" in sql:
                return _completed(argv, stdout="16.10\n")
            if "count(*) FROM pg_extension" in sql:
                return _completed(argv, stdout="2\n")
            if "information_schema.columns" in sql:
                return _completed(argv, stdout='[["widgets", "id"]]\n')
            if "setval(" in sql:
                assert "MAX(" in sql and "setval" in sql
                return _completed(argv, stdout="1\n")
            if "alembic_version" in sql:
                return _completed(argv, stdout="0011_rag_configs\n")
            if "current_setting('TimeZone')" in sql:
                db = argv[argv.index("-d") + 1]
                user = argv[argv.index("-U") + 1]
                return _completed(argv, stdout=f"{user}|{db}|Asia/Shanghai\n")
            if "has_database_privilege" in sql:
                return _completed(argv, stdout="f\n")
            if "RETURNING id" in sql:
                return _completed(argv, stdout="42\n")
            if "to_regclass" in sql:
                return _completed(argv, stdout="t\n")
            return _completed(argv, stdout="")
        return _completed(argv, returncode=0)


def test_pg_sandbox_happy_path_mapping_and_cleanup() -> None:
    fake = FakeSandboxDockerRunner()
    snapshot = dict(os.environ)
    with pgs.PgSandbox(runner=fake) as sandbox:
        assert fake.container_exists is True
        assert len(sandbox) == 8
        assert dict(sandbox) == sandbox.dsns
        assert sandbox["A08_CTR_DATABASE_URL"] == sandbox.dsns["A08_CTR_DATABASE_URL"]
        assert all(
            dsns_pw not in json.dumps(sandbox.non_sensitive_summary())
            for dsns_pw in sandbox.passwords
        )
        # 迁移应跑满 4 个库，env 中均剥除生产 URL 与 UV_DEFAULT_INDEX。
        upgrade_envs = [
            e
            for c, e in zip([c for c in fake.calls if c[0] == "uv"], fake.uv_envs, strict=False)
            if "upgrade" in c
        ]
        assert len(upgrade_envs) == 4
        mig_urls = [e["CAMPUSQA_MIGRATION_DATABASE_URL"] for e in upgrade_envs]
        assert len({urlsplit(u).path for u in mig_urls}) == 4
        for env in upgrade_envs:
            assert "DATABASE_URL" not in env
            assert "UV_DEFAULT_INDEX" not in env

    assert fake.container_exists is False
    assert fake.rm_calls == [["docker", "rm", "-f", "-v", FAKE_CID]]
    assert dict(os.environ) == snapshot


def test_pg_sandbox_exit_cleans_when_body_raises() -> None:
    fake = FakeSandboxDockerRunner()
    with pytest.raises(ValueError, match="模拟测试失败"):
        with pgs.PgSandbox(runner=fake):
            raise ValueError("模拟测试失败")
    assert fake.container_exists is False
    assert len(fake.rm_calls) == 1


def test_pg_sandbox_start_failure_redacts_logs_errors_and_cleans(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = FakeSandboxDockerRunner()
    sandbox = pgs.PgSandbox(runner=fake)
    fake.fail_alembic = True
    fake.leak_password = sandbox.migration_password
    fake.log_text = f"boot={sandbox.bootstrap_password} app={sandbox.runtime_password}\n"

    with pytest.raises(pgs.PgSandboxError) as excinfo:
        with sandbox:
            pass

    captured = capsys.readouterr()
    combined = f"{excinfo.value}\n{captured.out}\n{captured.err}"
    for pw in sandbox.passwords:
        assert pw not in combined
    assert "***" in str(excinfo.value) or "***" in captured.err
    assert fake.container_exists is False
    assert len(fake.rm_calls) == 1


def test_pg_sandbox_self_check_uses_regular_table_and_drops_it() -> None:
    fake = FakeSandboxDockerRunner()
    with pgs.PgSandbox(runner=fake) as sandbox:
        result = sandbox.self_check()
        assert result["alembicHead"] == "0011_rag_configs"
        assert result["seqProbeNextId"] == 42
        assert result["probeTableDropped"] is True
        assert result["migrateTempPrivilege"] is False

    joined_sql = "\n".join(fake.sql_calls)
    assert "TEMP TABLE" not in joined_sql.upper()
    assert "CREATE TABLE public._seq_probe" in joined_sql
    assert "DROP TABLE IF EXISTS public._seq_probe" in joined_sql
    assert fake.container_exists is False


# ---------------------------------------------------------------------------
# worktree_tool.create 与 pg_sandbox.run_command_cli 纯 mock 行为
# ---------------------------------------------------------------------------


class FakeCreateGitRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(argv))
        if "fetch" in argv:
            return _completed(argv, stdout="fetched\n")
        if "worktree" in argv and "add" in argv:
            idx = argv.index("add")
            target = Path(argv[idx + 1])
            (target / "Frontend").mkdir(parents=True)
            return _completed(argv, stdout=f"HEAD is now at fake {target}\n")
        if "worktree" in argv and "list" in argv:
            return _completed(argv, stdout="")
        return _completed(argv)


def test_create_worktree_defaults_to_standalone_offline_pnpm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_repo = tmp_path / "main_repo"
    (main_repo / "Frontend" / "node_modules").mkdir(parents=True)
    git_runner = FakeCreateGitRunner()
    pnpm_calls: list[tuple[list[str], str | None, dict[str, str] | None]] = []

    def fake_subprocess_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[-1:] == ["--version"]:
            return _completed(argv, stdout="v24.22.3\n")
        assert "--frozen-lockfile" in argv and "--prefer-offline" in argv
        assert "cwd" in kwargs
        cwd = kwargs["cwd"]
        assert isinstance(cwd, str)
        env = kwargs.get("env")
        assert env is None or isinstance(env, dict)
        pnpm_calls.append((list(argv), cwd, env))
        nm = Path(cwd) / "node_modules"
        nm.mkdir(exist_ok=True)
        return _completed(argv)

    fake_node_dir = tmp_path / "fake_node24"
    fake_node_dir.mkdir()
    (fake_node_dir / ("node.exe" if os.name == "nt" else "node")).write_text("", encoding="utf-8")
    fake_pnpm = tmp_path / "fake_corepack" / "12.30.1" / "bin" / "pnpm.mjs"
    fake_pnpm.parent.mkdir(parents=True)
    fake_pnpm.write_text("// fake pnpm entry\n", encoding="utf-8")
    monkeypatch.setenv("CAMPUSQA_NODE24_DIR", str(fake_node_dir))
    monkeypatch.setenv("CAMPUSQA_PNPM_MJS", str(fake_pnpm))
    monkeypatch.setattr(wt.subprocess, "run", fake_subprocess_run)
    created = wt.create_worktree(
        "wt-standalone-unit",
        "feat/unit-standalone",
        base="origin/main",
        temp_root=tmp_path,
        repo_root=main_repo,
        runner=git_runner,
        environ={
            "UV_DEFAULT_INDEX": "https://should-be-removed",
            "CAMPUSQA_NODE24_DIR": str(fake_node_dir),
            "CAMPUSQA_PNPM_MJS": str(fake_pnpm),
        },
    )
    assert created == tmp_path / "wt-standalone-unit"
    assert len(pnpm_calls) == 1
    argv, cwd, env = pnpm_calls[0]
    assert cwd == str(created / "Frontend")
    assert argv[-3:] == ["install", "--frozen-lockfile", "--prefer-offline"]
    assert env is not None and "UV_DEFAULT_INDEX" not in env
    path_key = next(k for k in env if k.upper() == "PATH")
    assert Path(env[path_key].split(os.pathsep)[0]) == dev.node24_dir()
    assert not os.path.isjunction(created / "Frontend" / "node_modules")

    # git fetch origin 必须先于 worktree add。
    flat = [" ".join(c) for c in git_runner.calls]
    fetch_idx = next(i for i, s in enumerate(flat) if "fetch origin" in s)
    add_idx = next(i for i, s in enumerate(flat) if "worktree add" in s)
    assert fetch_idx < add_idx


def test_create_worktree_explicit_junction_uses_cmd_mklink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_repo = tmp_path / "main_repo"
    target_nm = main_repo / "Frontend" / "node_modules"
    target_nm.mkdir(parents=True)
    (target_nm / "keep.txt").write_text("keep", encoding="utf-8")
    git_runner = FakeCreateGitRunner()
    mklink_calls: list[list[str]] = []

    def fake_subprocess_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        mklink_calls.append(list(argv))
        assert argv[:4] == ["cmd", "/c", "mklink", "/J"]
        link = Path(argv[4])
        target = Path(argv[5])
        _make_junction(link, target)
        return _completed(argv)

    monkeypatch.setattr(wt.subprocess, "run", fake_subprocess_run)
    created = wt.create_worktree(
        "wt-junction-unit",
        "feat/unit-junction",
        deps="junction",
        temp_root=tmp_path,
        repo_root=main_repo,
        runner=git_runner,
    )
    link = created / "Frontend" / "node_modules"
    try:
        assert len(mklink_calls) == 1
        assert mklink_calls[0][:4] == ["cmd", "/c", "mklink", "/J"]
        assert mklink_calls[0][4] == str(link)
        assert mklink_calls[0][5] == str(target_nm)
        assert os.path.isjunction(link)
        assert (target_nm / "keep.txt").read_text(encoding="utf-8") == "keep"
    finally:
        _remove_junction_if_present(link)


def test_run_command_cli_passthrough_exit_code_and_clean_child_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_docker = FakeSandboxDockerRunner()
    child_calls: list[tuple[list[str], dict[str, str]]] = []

    real_invoke_runner = fake_docker.__call__

    def combined_runner(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if argv[0] == "child-probe":
            env = kwargs.get("env")
            assert isinstance(env, dict)
            child_calls.append((list(argv), dict(env)))
            return _completed(argv, returncode=7, stdout="child ran\n")
        return real_invoke_runner(argv, **kwargs)

    instance = pgs.PgSandbox(runner=combined_runner)
    monkeypatch.setattr(pgs, "PgSandbox", lambda *a, **kw: instance)
    base = dict(os.environ)
    base["UV_DEFAULT_INDEX"] = "https://should-not-leak"
    base["DATABASE_URL"] = "postgresql://should-not-leak"
    monkeypatch.setenv("UV_DEFAULT_INDEX", base["UV_DEFAULT_INDEX"])
    monkeypatch.setenv("DATABASE_URL", base["DATABASE_URL"])

    rc = pgs.run_command_cli(["--", "child-probe", "--flag"], keep=False)
    assert rc == 7
    assert len(child_calls) == 1
    _, child_env = child_calls[0]
    for name in pgs.DSN_ENV_NAMES:
        assert name in child_env
    assert child_env["CAMPUSQA_REQUIRE_DB_TESTS"] == "1"
    assert "UV_DEFAULT_INDEX" not in child_env
    assert "DATABASE_URL" not in child_env
    assert fake_docker.container_exists is False

    out = capsys.readouterr().out
    for pw in instance.passwords:
        assert pw not in out
    for real_dsn in instance.dsns.values():
        assert real_dsn not in out
    assert "***" in out


def test_default_node_and_pnpm_discovery_is_portable(tmp_path: Path) -> None:
    # 无个人绝对路径、模拟 corepack 多版本缓存时选最新版本，且环境变量优先覆盖。
    local_app = tmp_path / "LocalAppData"
    old_pnpm = local_app / "node" / "corepack" / "v1" / "pnpm" / "9.15.0" / "bin" / "pnpm.mjs"
    new_pnpm = local_app / "node" / "corepack" / "v1" / "pnpm" / "12.30.1" / "bin" / "pnpm.mjs"
    for p in (old_pnpm, new_pnpm):
        p.parent.mkdir(parents=True)
        p.write_text("// fake\n", encoding="utf-8")
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    env = {
        "LOCALAPPDATA": str(local_app),
        "HOME": str(fake_home),
        "PATH": str(tmp_path / "empty-bin"),
    }

    found_pnpm = Path(dev._discover_pnpm_mjs(env))
    assert found_pnpm == new_pnpm.resolve() or found_pnpm == new_pnpm

    custom_node = tmp_path / "custom-node24"
    assert dev._discover_node24_dir({**env, "CAMPUSQA_NODE24_DIR": str(custom_node)}) == str(
        custom_node
    )
    assert dev._discover_pnpm_mjs({**env, "CAMPUSQA_PNPM_MJS": str(new_pnpm)}) == str(new_pnpm)

    # 无 corepack 缓存且无环境变量覆盖时，回退路径也基于传入用户目录而非固定个人用户名。
    empty_env = {"LOCALAPPDATA": str(tmp_path / "empty_local"), "HOME": str(fake_home), "PATH": ""}
    fallback_pnpm = Path(dev._discover_pnpm_mjs(empty_env))
    assert str(tmp_path) in str(fallback_pnpm)
