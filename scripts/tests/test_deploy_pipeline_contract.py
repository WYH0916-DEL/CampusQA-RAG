"""CD 发布工作流与 root 发布脚本的静态安全契约纯单测（不连服务器、不执行部署）。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"
SCRIPT = ROOT / "Backend" / "scripts" / "deploy_release.sh"


def test_deploy_workflow_manual_only_no_self_overwrite() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "workflow_run" not in text
    assert "workflow_dispatch:" in text
    assert "environment: production" in text
    assert "refs/heads/main" in text
    assert "deploy-main" in text
    assert "check-runs" in text and "completed" in text and "success" in text
    assert "sudo install" not in text
    assert "/usr/local/sbin/campusqa-deploy" in text
    assert "sudo -n /usr/local/sbin/campusqa-deploy" in text
    assert "StrictHostKeyChecking=yes" in text
    assert "if: always()" in text


def test_deploy_script_static_safety_guards() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    assert 'readonly EXPECTED_SCRIPT="/usr/local/sbin/campusqa-deploy"' in text
    assert "must run as root" in text
    assert "^/tmp/campusqa-release-[0-9a-f]{40}-[0-9]+\\.tar\\.gz$" in text
    assert "sha256sum -c --strict" in text
    assert "unsafe tar member" in text
    assert "rollback_and_exit" in text and "ROLLBACK_RESULT=OK" in text
    assert "write_deployed_sha \"$PREV_SHA\"" in text
    assert "systemd_restart_failed" in text and "health_check_failed" in text
    assert "REUSE_IMMUTABLE_RELEASE" in text
    assert "BACKUP_DIR" not in text
    code_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert "downgrade" not in "\n".join(code_lines).lower()
    assert "sudo install" not in text


def test_deploy_script_bash_syntax() -> None:
    import os

    bash = shutil.which("bash")
    assert bash is not None, "bash executable required for syntax check"
    # 使用最小环境避免嵌套 MSYS bash 共享内存/命名对象冲突，跨 CI 平台稳定。
    clean_env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "COMSPEC": os.environ.get("COMSPEC", ""),
    }
    proc = subprocess.run(
        [bash, "--noprofile", "--norc", "-n", str(SCRIPT)],
        capture_output=True,
        text=True,
        env=clean_env,
    )
    assert proc.returncode == 0, f"bash -n failed: {proc.stderr}"
