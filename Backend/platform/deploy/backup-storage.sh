#!/usr/bin/env sh
# CampusQA 文件存储卷逻辑备份：生成含清单与 SHA-256 的 tar 归档。
# 必需环境：FILE_ROOT（被备份的 storage 根目录）；可选 DATABASE_DUMP（同批次数据库 dump，写入清单绑定其 SHA-256）。
# 用法：backup-storage.sh <backup-dir>
# 退出码：0 成功；2 参数/源目录错误；3 源目录含不支持的条目；4 备份期间源文件发生变化。
set -eu
umask 077

: "${FILE_ROOT:?请设置 FILE_ROOT（文件存储根目录）}"
BACKUP_DIR="${1:-./backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

if [ -z "${PYTHON_BIN:-}" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    echo "缺少 Python（可设置 PYTHON_BIN），无法生成文件卷清单" >&2
    exit 2
  fi
fi

"$PYTHON_BIN" - "$BACKUP_DIR" "$STAMP" <<'PY'
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

backup_dir = Path(sys.argv[1]).resolve()
stamp = sys.argv[2]
source_root = Path(os.environ["FILE_ROOT"]).resolve()


def fail(message: str, code: int) -> "NoReturn":
    print(message, file=sys.stderr)
    raise SystemExit(code)


if not source_root.is_dir():
    fail(f"FILE_ROOT 不存在或不是目录：{source_root}", 2)
if backup_dir == source_root or source_root in backup_dir.parents:
    fail("BACKUP_DIR 不能位于 FILE_ROOT 内，避免把备份自身纳入扫描", 2)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def scan(root: Path) -> tuple[list[dict[str, object]], list[str], int]:
    files: list[dict[str, object]] = []
    directories: list[str] = []
    total = 0
    for current, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dirnames.sort()
        filenames.sort()
        current_path = Path(current)
        for name in dirnames:
            path = current_path / name
            if path.is_symlink():
                fail(f"源存储含符号链接目录，拒绝备份：{path.relative_to(root).as_posix()}", 3)
            relative = path.relative_to(root).as_posix()
            directories.append(relative)
        for name in filenames:
            path = current_path / name
            try:
                info = path.lstat()
            except OSError as exc:
                fail(f"读取源文件状态失败：{path}：{type(exc).__name__}", 3)
            relative = path.relative_to(root).as_posix()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                fail(f"源存储含符号链接或非常规文件，拒绝备份：{relative}", 3)
            try:
                digest = sha256_file(path)
                after = path.stat()
            except OSError as exc:
                fail(f"读取源文件失败：{relative}：{type(exc).__name__}", 3)
            if after.st_size != info.st_size or after.st_mtime_ns != info.st_mtime_ns:
                fail(f"备份期间源文件发生变化，请暂停写入后重试：{relative}", 4)
            files.append(
                {
                    "path": relative,
                    "size": info.st_size,
                    "mtimeNs": info.st_mtime_ns,
                    "sha256": digest,
                }
            )
            total += info.st_size
    return files, directories, total


first_files, first_dirs, first_total = scan(source_root)
manifest: dict[str, object] = {
    "format": "campusqa-storage-manifest-v1",
    "createdAt": datetime.now(timezone.utc).isoformat(),
    "stamp": stamp,
    "fileCount": len(first_files),
    "totalBytes": first_total,
    "directories": first_dirs,
    "files": first_files,
}

database_dump_env = os.environ.get("DATABASE_DUMP", "").strip()
database_dump: Path | None = None
if database_dump_env:
    database_dump = Path(database_dump_env).resolve()
    if not database_dump.is_file():
        fail(f"DATABASE_DUMP 不存在或不是普通文件：{database_dump}", 2)
    manifest["databaseDumpName"] = database_dump.name
    manifest["databaseDumpSha256"] = sha256_file(database_dump)

target = backup_dir / f"campusqa-storage-{stamp}.tar"
if target.exists():
    target = backup_dir / f"campusqa-storage-{stamp}-{uuid.uuid4().hex[:8]}.tar"
temp_archive = backup_dir / f".campusqa-storage-{stamp}-{uuid.uuid4().hex}.tmp"
published = False
try:
    with tarfile.open(temp_archive, "w") as archive:
        for relative in first_dirs:
            info = tarfile.TarInfo(name=f"payload/{relative}")
            info.type = tarfile.DIRTYPE
            info.mode = 0o700
            info.mtime = 0
            archive.addfile(info)
        for entry in first_files:
            relative = str(entry["path"])
            path = source_root / relative
            info = tarfile.TarInfo(name=f"payload/{relative}")
            info.size = int(entry["size"])
            info.mode = 0o600
            info.mtime = 0
            with path.open("rb") as handle:
                archive.addfile(info, handle)
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode(
            "utf-8"
        )
        manifest_info = tarfile.TarInfo(name="manifest.json")
        manifest_info.size = len(manifest_bytes)
        manifest_info.mode = 0o600
        manifest_info.mtime = 0
        archive.addfile(manifest_info, io.BytesIO(manifest_bytes))

    second_files, second_dirs, second_total = scan(source_root)
    if (
        second_files != first_files
        or second_dirs != first_dirs
        or second_total != first_total
    ):
        fail("备份期间源存储发生变化，已丢弃本次归档，请暂停写入后重试", 4)
    if database_dump is not None and sha256_file(database_dump) != manifest["databaseDumpSha256"]:
        fail("备份期间 DATABASE_DUMP 发生变化，已丢弃本次归档，请重新备份", 4)

    os.replace(temp_archive, target)
    published = True
finally:
    if not published:
        try:
            temp_archive.unlink(missing_ok=True)
        except OSError:
            pass

archive_digest = sha256_file(target)
print(
    f"storage_backup_ok archive={target} files={len(first_files)} bytes={first_total} "
    f"sha256={archive_digest}"
)
if database_dump is not None:
    print(f"database_dump_bound file={database_dump.name} sha256={manifest['databaseDumpSha256']}")
PY
