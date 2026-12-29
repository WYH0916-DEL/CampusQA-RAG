"""CD 发布工作流、CI 门禁脚本与 root 发布器的纯 Python 安全契约测试（0 子进程依赖）。"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SCRIPT = ROOT / "Backend" / "scripts" / "deploy_release.sh"
GATE_SCRIPT = ROOT / "scripts" / "check_release_ci_gate.py"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("check_release_ci_gate_test", GATE_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _all_green_runs(sha: str, base_id: int = 1) -> list[dict]:
    return [
        {
            "id": base_id + idx,
            "name": name,
            "status": "completed",
            "conclusion": "success",
            "head_sha": sha,
        }
        for idx, name in enumerate(
            ("docs-and-lint", "test-offline", "test-pg", "frontend", "scripts-unit-tests")
        )
    ]


def _strip_heredocs(text: str) -> str:
    """去掉所有 heredoc 正文，只保留 root 主 shell 直接执行的代码行。"""
    kept: list[str] = []
    active_tag: str | None = None
    for line in text.splitlines():
        if active_tag is not None:
            if line.strip() == active_tag:
                active_tag = None
            continue
        m = re.search(r"<<'([A-Z_]+)'", line)
        if m:
            active_tag = m.group(1)
        kept.append(line)
    assert active_tag is None, f"unclosed heredoc in test parser: {active_tag}"
    return "\n".join(kept)


def test_deploy_workflow_auto_main_and_manual_guard_no_self_overwrite_inline_env_gate() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "workflow_run" not in text
    assert "push:" in text
    assert 'branches: ["main"]' in text
    assert "workflow_dispatch:" in text
    assert "environment: production" in text
    assert "refs/heads/main" in text
    assert "deploy-main" in text
    assert "ref: ${{ github.sha }}" in text
    assert 'TARGET_SHA="$(git rev-parse HEAD)"' in text
    assert "seq 1 45" in text
    assert "cancel-in-progress: false" in text
    # 防过期 SHA 覆盖：latest-main 守卫必须在 CI 门禁通过之后、构建与 SSH 部署之前，
    # 且通过 GITHUB_OUTPUT + 后续 step 的 if 条件真正跳过后续步骤（run 内 exit 0 不会跳过后续 step）。
    guard_idx = text.index("校验仍为最新 main")
    assert text.index("check_release_ci_gate.py") < guard_idx
    assert guard_idx < text.index("安装 Node 24")
    assert guard_idx < text.index("云端构建前端不可变 dist")
    assert guard_idx < text.index("sudo -n /usr/local/sbin/campusqa-deploy")
    assert "id: latest-main" in text
    assert 'echo "proceed=false" >> "$GITHUB_OUTPUT"' in text
    assert 'echo "proceed=true" >> "$GITHUB_OUTPUT"' in text
    assert "exit 0" not in text.split("id: latest-main", 1)[1].split("安装 Node 24", 1)[0]
    blocks = re.split(r"\n      - (?=name: )", "\n" + text.split("steps:\n", 1)[1])[1:]
    guard_pos = next(i for i, b in enumerate(blocks) if b.startswith("name: 校验仍为最新 main"))
    for block in blocks[guard_pos + 1 :]:
        if block.startswith("name: 清理 runner"):
            assert "if: always()" in block
        else:
            assert "if: steps.latest-main.outputs.proceed == 'true'" in block, block[:60]
    assert "sudo install" not in text
    assert "sudo -n /usr/local/sbin/campusqa-deploy" in text
    assert "StrictHostKeyChecking=yes" in text
    assert "if: always()" in text
    # CI 门禁行内传环境变量且使用可单测的脚本，避免同 step 写 $GITHUB_ENV 的 KeyError。
    assert 'RELEASE_SHA="$TARGET_SHA" python3 scripts/check_release_ci_gate.py' in text
    assert "scripts/check_release_ci_gate.py" in text
    assert 'os.environ["RELEASE_SHA"]' not in text


def test_deploy_script_unprivileged_build_and_root_lock_guards() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'readonly EXPECTED_SCRIPT="/usr/local/sbin/campusqa-deploy"' in text
    assert 'readonly BUILD_USER="deploy"' in text
    assert 'runuser -u "$BUILD_USER" -- env -i' in text
    assert 'bash --noprofile --norc -s --' in text
    assert "m.isfile() or m.isdir()" in text and "m.mode & 0o6000" in text
    assert '"$UV" venv' in text and '"$UV" pip install' in text
    assert "chown -h -R root:root \"$RELEASE_DIR\"" in text
    assert "post-build root lock failed" in text
    assert 'readonly UV' not in text and "UV_BIN" in text
    assert "sha256sum -c --strict" in text
    assert "rollback_and_exit" in text and "ROLLBACK_RESULT=OK" in text
    assert 'write_deployed_sha "$PREV_SHA"' in text
    assert "systemd_restart_failed" in text and "health_check_failed" in text
    assert "REUSE_IMMUTABLE_RELEASE" in text and "BACKUP_DIR" not in text
    assert "sudo install" not in text
    code_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert "downgrade" not in "\n".join(code_lines).lower()


def test_deploy_script_root_never_executes_archive_python_and_ancestor_guard() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    # readlink -f 只做路径元数据解析（取解释器真实路径字符串），不执行文件；排除该路径解析行后检查执行行。
    root_direct = "\n".join(
        line for line in _strip_heredocs(text).splitlines() if "readlink" not in line
    )
    assert ".venv/bin/python" not in root_direct
    assert "alembic -c" not in root_direct and "-m alembic" not in root_direct
    assert "import app" not in root_direct

    # 归档代码执行只允许出现在三个明确 runuser 降权 heredoc 块内（build 为 deploy，迁移/预检为 campusqa）。
    for tag, user_marker in (
        ("BUILD_EOF", 'runuser -u "$BUILD_USER" -- env -i'),
        ("MIGRATE_EOF", "runuser -u campusqa -- env -i"),
        ("PRECHECK_EOF", "runuser -u campusqa -- env -i"),
    ):
        open_idx = next(i for i, line in enumerate(text.splitlines()) if f"<<'{tag}'" in line)
        preceding = "\n".join(text.splitlines()[max(0, open_idx - 12) : open_idx])
        assert user_marker in preceding, f"{tag} must be launched by {user_marker}"
        assert tag in text[text.index(f"<<'{tag}'") :]

    assert "assert_root_owned_ancestors()" in text
    for target in (
        'assert_root_owned_ancestors "$(dirname "$SELF_REAL")"',
        'assert_root_owned_ancestors "$(dirname "$UV_BIN")"',
        'assert_root_owned_ancestors "$(dirname "$BASE_PYTHON")"',
    ):
        assert target in text
    assert '"$cur" = "/"' in text and "-perm /022" in text


def test_deploy_script_heredocs_balanced_and_ci_bash_n_guard() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    stack: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        m = re.search(r"<<'([A-Z_]+)'", s)
        if m:
            stack.append(m.group(1))
        elif s in ("PY", "BUILD_EOF", "MIGRATE_EOF", "PRECHECK_EOF"):
            assert stack and stack[-1] == s, f"unbalanced heredoc close: {s}"
            stack.pop()
    assert stack == []

    ci_text = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "bash -n" in ci_text and "Backend/scripts/*.sh" in ci_text


def test_ci_gate_evaluate_check_runs_logic() -> None:
    gate = _load_gate_module()
    sha = "a" * 40
    assert gate.evaluate_check_runs({"check_runs": _all_green_runs(sha)}, sha) == []

    missing = _all_green_runs(sha)[:-1]
    errs = gate.evaluate_check_runs({"check_runs": missing}, sha)
    assert errs and "scripts-unit-tests" in errs[0]

    failed = _all_green_runs(sha)
    failed[1]["conclusion"] = "failure"
    assert gate.evaluate_check_runs({"check_runs": failed}, sha)

    wrong_head = _all_green_runs(sha)
    wrong_head[0]["head_sha"] = "b" * 40
    assert gate.evaluate_check_runs({"check_runs": wrong_head}, sha)

    assert gate.evaluate_check_runs({"check_runs": _all_green_runs(sha)}, "not-a-sha")


def test_ci_gate_uses_latest_check_run_per_job_not_any_historical_success() -> None:
    gate = _load_gate_module()
    sha = "a" * 40

    # 旧 success（id 小）+ 最新 rerun failure（id 大）=> 必须拒绝。
    old_ok_new_fail = _all_green_runs(sha, base_id=100)
    old_ok_new_fail.append(
        {"id": 999, "name": "test-pg", "status": "completed", "conclusion": "failure", "head_sha": sha}
    )
    assert gate.evaluate_check_runs({"check_runs": old_ok_new_fail}, sha)

    # 旧 failure（id 更小）+ 最新 rerun success => 通过。
    old_fail_new_ok = _all_green_runs(sha, base_id=200)
    earlier_fail = dict(old_fail_new_ok[1])
    earlier_fail["id"] = 5
    earlier_fail["conclusion"] = "failure"
    old_fail_new_ok.insert(0, earlier_fail)
    assert gate.evaluate_check_runs({"check_runs": old_fail_new_ok}, sha) == []

    # 旧 success + 最新 rerun 仍在 running/queued => 防抢跑，必须拒绝。
    rerunning = _all_green_runs(sha, base_id=100)
    pending = dict(rerunning[0])
    pending["id"] = 1000
    pending["status"] = "in_progress"
    pending["conclusion"] = None
    rerunning.append(pending)
    assert gate.evaluate_check_runs({"check_runs": rerunning}, sha)

    # 无 id 字段时按列表顺序取最后一条同名 run。
    no_id = [{k: v for k, v in r.items() if k != "id"} for r in old_ok_new_fail]
    assert gate.evaluate_check_runs({"check_runs": no_id}, sha)


def test_ci_gate_main_missing_env_fails_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = _load_gate_module()
    for key in ("RELEASE_SHA", "GH_TOKEN", "GITHUB_TOKEN", "GITHUB_REPOSITORY"):
        monkeypatch.delenv(key, raising=False)
    assert gate.main() == 2


def test_deploy_script_writes_file_root_to_both_ctr_and_user_env() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert "for env_file in /etc/campusqa/ctr.env /etc/campusqa/user.env; do" in script
    assert 'sed -i '/^FILE_ROOT=/d' "$env_file"' in script
    assert 'printf 'FILE_ROOT=/var/www/campusqa/shared-storage
' >> "$env_file"' in script
