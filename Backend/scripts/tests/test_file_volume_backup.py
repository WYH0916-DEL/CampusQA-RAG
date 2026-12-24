"""G5-C 文件卷逻辑备份/恢复核验演练（不依赖数据库；显式运行，不由默认 pytest 收集）。

需要可用的 POSIX sh（SH_BIN 或 PATH 中 sh）与当前 Python（PYTHON_BIN 可覆盖）。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEPLOY = ROOT / "Backend" / "platform" / "deploy"


def _sh() -> str:
    candidate = os.environ.get("SH_BIN") or shutil.which("sh")
    if not candidate:
        raise SystemExit("找不到 sh；请设置 SH_BIN")
    return candidate


def _run(
    script: str, args: list[str], extra_env: dict[str, str]
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    sh_dir = Path(_sh()).parent
    env["PATH"] = os.pathsep.join(
        [str(sh_dir), str(sh_dir.parent / "mingw64" / "bin"), env.get("PATH", "")]
    )
    env["PYTHON_BIN"] = sys.executable
    env.update(extra_env)
    return subprocess.run(
        [_sh(), str(DEPLOY / script), *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def _make_source(root: Path) -> None:
    (root / "documents" / "2026").mkdir(parents=True)
    (root / "empty-dir" / "nested-empty").mkdir(parents=True)
    (root / "documents" / "2026" / "original.pdf").write_bytes(
        b"%PDF-1.7\n" + bytes(range(256))
    )
    (root / "documents" / "2026" / "preview.png").write_bytes(
        b"\x89PNG\r\n\x1a\npreview-bytes"
    )
    (root / "documents" / "2026" / "政策 预览.txt").write_text(
        "校园政策原文预览\n第二行\n", encoding="utf-8"
    )
    (root / "empty.bin").write_bytes(b"")


def _assert_restored(source: Path, restore: Path) -> None:
    assert (restore / "documents" / "2026" / "original.pdf").read_bytes() == (
        source / "documents" / "2026" / "original.pdf"
    ).read_bytes()
    assert (restore / "documents" / "2026" / "preview.png").read_bytes() == (
        source / "documents" / "2026" / "preview.png"
    ).read_bytes()
    assert (restore / "documents" / "2026" / "政策 预览.txt").read_bytes() == (
        source / "documents" / "2026" / "政策 预览.txt"
    ).read_bytes()
    assert (restore / "empty.bin").read_bytes() == b""
    assert (restore / "empty-dir" / "nested-empty").is_dir()


def _tamper(source_archive: Path, target_archive: Path) -> None:
    with (
        tarfile.open(source_archive, "r:") as incoming,
        tarfile.open(target_archive, "w") as outgoing,
    ):
        for member in incoming.getmembers():
            if not member.isfile():
                outgoing.addfile(member)
                continue
            handle = incoming.extractfile(member)
            assert handle is not None
            payload = handle.read()
            if member.name.endswith("original.pdf"):
                payload = bytes([payload[0] ^ 0xFF]) + payload[1:]
            member.size = len(payload)
            outgoing.addfile(member, io.BytesIO(payload))


def _inject_drive_path(source_archive: Path, target_archive: Path) -> None:
    """构造带 Windows 盘符相对路径的对抗归档，确认恢复脚本在写文件前拒绝。"""

    with tarfile.open(source_archive, "r:") as incoming:
        members = incoming.getmembers()
        manifest_member = next(m for m in members if m.name == "manifest.json")
        manifest_handle = incoming.extractfile(manifest_member)
        assert manifest_handle is not None
        manifest = json.loads(manifest_handle.read())
        payload = b"escape-probe"
        relative = "D:/escape_marker.txt"
        manifest["files"].append(
            {
                "path": relative,
                "size": len(payload),
                "mtimeNs": 0,
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
        manifest["fileCount"] = len(manifest["files"])
        manifest["totalBytes"] = int(manifest["totalBytes"]) + len(payload)
        manifest_bytes = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        with tarfile.open(target_archive, "w") as outgoing:
            for member in members:
                if member.name == "manifest.json":
                    continue
                data = incoming.extractfile(member).read() if member.isfile() else None
                if data is not None:
                    member.size = len(data)
                    outgoing.addfile(member, io.BytesIO(data))
                else:
                    outgoing.addfile(member)
            manifest_info = tarfile.TarInfo(name="manifest.json")
            manifest_info.size = len(manifest_bytes)
            manifest_info.mode = 0o600
            outgoing.addfile(manifest_info, io.BytesIO(manifest_bytes))
            probe_info = tarfile.TarInfo(name=f"payload/{relative}")
            probe_info.size = len(payload)
            probe_info.mode = 0o600
            outgoing.addfile(probe_info, io.BytesIO(payload))


def main() -> int:
    with tempfile.TemporaryDirectory(
        prefix="campusqa-g5c-files-", ignore_cleanup_errors=True
    ) as temp:
        tmp = Path(temp)
        source = tmp / "storage"
        backup = tmp / "backups"
        dump = tmp / "campusqa-test.dump"
        _make_source(source)
        dump.write_bytes(b"PGDMP synthetic dump for pairing test\n")
        env = {"FILE_ROOT": str(source), "DATABASE_DUMP": str(dump)}

        backed_up = _run("backup-storage.sh", [str(backup)], env)
        print("backup_rc=", backed_up.returncode)
        print(backed_up.stdout.strip())
        if backed_up.returncode != 0:
            print(backed_up.stderr)
            return 1
        archives = sorted(backup.glob("campusqa-storage-*.tar"))
        assert len(archives) == 1, archives
        archive = archives[0]
        assert "storage_backup_ok" in backed_up.stdout and "files=4" in backed_up.stdout
        assert "database_dump_bound" in backed_up.stdout

        restore = tmp / "restore"
        verified = _run("verify-storage-restore.sh", [str(archive), str(restore)], env)
        print("verify_rc=", verified.returncode)
        print(verified.stdout.strip())
        if verified.returncode != 0:
            print(verified.stderr)
            return 1
        assert "storage_restore_ok" in verified.stdout and "files=4" in verified.stdout
        assert "database_dump_verified" in verified.stdout
        _assert_restored(source, restore)

        # 非空恢复目标拒绝覆盖且保留原文件。
        marker = restore / "keep.txt"
        marker.write_text("must-not-be-overwritten", encoding="utf-8")
        refused = _run("verify-storage-restore.sh", [str(archive), str(restore)], env)
        print("nonempty_rc=", refused.returncode)
        assert (
            refused.returncode == 7
            and marker.read_text(encoding="utf-8") == "must-not-be-overwritten"
        )

        # 数据库 dump 哈希不匹配：恢复内容校验失败。
        bad_dump = tmp / "bad.dump"
        bad_dump.write_bytes(b"tampered dump\n")
        mismatch = _run(
            "verify-storage-restore.sh",
            [str(archive), str(tmp / "restore-bad-dump")],
            {**env, "DATABASE_DUMP": str(bad_dump)},
        )
        print("dump_mismatch_rc=", mismatch.returncode)
        assert mismatch.returncode == 3 and "DATABASE_DUMP SHA-256" in mismatch.stderr

        # 归档内容被篡改：恢复时按清单 SHA-256 拒绝。
        tampered = tmp / "tampered.tar"
        _tamper(archive, tampered)
        tampered_result = _run(
            "verify-storage-restore.sh",
            [str(tampered), str(tmp / "restore-tampered")],
            env,
        )
        print("tampered_rc=", tampered_result.returncode)
        assert tampered_result.returncode == 3 and "SHA-256" in tampered_result.stderr

        # Windows 盘符路径逃逸：必须在写文件前被拒绝，不得写到恢复目录外。
        drive_archive = tmp / "drive-escape.tar"
        _inject_drive_path(archive, drive_archive)
        drive_result = _run(
            "verify-storage-restore.sh",
            [str(drive_archive), str(tmp / "restore-drive")],
            env,
        )
        print("drive_escape_rc=", drive_result.returncode)
        assert drive_result.returncode == 3 and "D:" in drive_result.stderr
        assert not (tmp / "restore-drive" / "escape_marker.txt").exists()

        # 备份目录位于 FILE_ROOT 内时拒绝，避免把归档自身扫描进清单。
        inside = _run(
            "backup-storage.sh",
            [str(source / "backups")],
            {"FILE_ROOT": str(source)},
        )
        print("inside_backup_dir_rc=", inside.returncode)
        assert (
            inside.returncode == 2
            and "BACKUP_DIR" in inside.stderr
            and "FILE_ROOT" in inside.stderr
        )
    print("file_volume_backup_test_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
