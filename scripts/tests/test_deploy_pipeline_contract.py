"""CD 发布工作流与 root 发布脚本的静态安全契约纯单测（纯 Python，跨平台零子进程依赖）。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "deploy.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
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
    assert 'write_deployed_sha "$PREV_SHA"' in text
    assert "systemd_restart_failed" in text and "health_check_failed" in text
    assert "REUSE_IMMUTABLE_RELEASE" in text
    assert "BACKUP_DIR" not in text
    code_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert "downgrade" not in "\n".join(code_lines).lower()
    assert "sudo install" not in text


def test_deploy_script_heredocs_and_ci_bash_n_guard() -> None:
    text = SCRIPT.read_text(encoding="utf-8")
    opening = text.count("<<'PY'")
    closing = sum(1 for line in text.splitlines() if line.strip() == "PY")
    assert opening == 3 and closing == opening

    ci_text = CI_WORKFLOW.read_text(encoding="utf-8")
    assert "bash -n" in ci_text and "Backend/scripts/*.sh" in ci_text
