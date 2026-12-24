#!/usr/bin/env sh
# CampusQA 文件存储卷恢复核验：从 backup-storage.sh 归档恢复到空目录，逐文件校验 SHA-256。
# 用法：verify-storage-restore.sh <storage-archive.tar> <restore-dir>
# 可选环境：DATABASE_DUMP（归档清单绑定了数据库 dump 时必须提供，校验其 SHA-256）。
# 退出码：0 成功；2 参数/归档格式错误；3 内容校验失败；7 目标目录非空。
set -eu
umask 077

if [ "$#" -ne 2 ]; then
  echo "用法：$0 <storage-archive.tar> <restore-dir>" >&2
  exit 2
fi
ARCHIVE="$1"
RESTORE_DIR="$2"

if [ -z "${PYTHON_BIN:-}" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    echo "缺少 Python（可设置 PYTHON_BIN），无法校验文件卷" >&2
    exit 2
  fi
fi

"$PYTHON_BIN" - "$ARCHIVE" "$RESTORE_DIR" <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
from pathlib import Path, PurePosixPath

archive_path = Path(sys.argv[1])
restore_dir = Path(sys.argv[2]).resolve()


def fail(message: str, code: int) -> "NoReturn":
    print(message, file=sys.stderr)
    raise SystemExit(code)


if not archive_path.is_file():
    fail(f"归档不存在或不是普通文件：{archive_path}", 2)
if restore_dir.exists():
    if not restore_dir.is_dir() or any(restore_dir.iterdir()):
        fail(f"恢复目标必须为空目录（拒绝覆盖）：{restore_dir}", 7)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def valid_relative(raw: object) -> str:
    if not isinstance(raw, str) or not raw:
        fail("清单包含非法相对路径", 3)
    path = PurePosixPath(raw)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        fail(f"清单包含路径穿越或绝对路径：{raw}", 3)
    if ":" in raw or "\\" in raw or "\x00" in raw:
        fail(f"清单包含非法路径字符：{raw!r}", 3)
    return raw


def safe_restore_target(relative: str) -> Path:
    """Windows 盘符/UNC 与任何解析后逃出恢复根目录的路径一律拒绝。"""

    candidate = (restore_dir / relative).resolve()
    if candidate == restore_dir or restore_dir not in candidate.parents:
        fail(f"恢复目标越出恢复目录：{relative}", 3)
    return candidate


try:
    archive = tarfile.open(archive_path, "r:")
except (tarfile.TarError, OSError) as exc:
    fail(f"无法读取存储归档：{type(exc).__name__}", 2)

with archive:
    try:
        members = archive.getmembers()
    except (tarfile.TarError, OSError) as exc:
        fail(f"归档目录损坏：{type(exc).__name__}", 2)
    by_name: dict[str, tarfile.TarInfo] = {}
    for member in members:
        if member.name in by_name:
            fail(f"归档含重复条目：{member.name}", 3)
        by_name[member.name] = member
    manifest_member = by_name.get("manifest.json")
    if manifest_member is None or not manifest_member.isfile():
        fail("归档缺少 manifest.json", 2)
    manifest_file = archive.extractfile(manifest_member)
    if manifest_file is None:
        fail("无法读取 manifest.json", 2)
    try:
        manifest = json.load(manifest_file)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        fail(f"manifest.json 无法解析：{type(exc).__name__}", 2)
    if not isinstance(manifest, dict) or manifest.get("format") != "campusqa-storage-manifest-v1":
        fail("manifest.json 格式版本不受支持", 2)
    files = manifest.get("files")
    directories = manifest.get("directories")
    if not isinstance(files, list) or not isinstance(directories, list):
        fail("manifest.json 缺少 files/directories 列表", 2)
    declared_dirs: list[str] = []
    for raw in directories:
        relative = valid_relative(raw)
        if relative in declared_dirs:
            fail(f"清单含重复目录：{relative}", 3)
        declared_dirs.append(relative)
    declared_files: dict[str, dict[str, object]] = {}
    total = 0
    for item in files:
        if not isinstance(item, dict):
            fail("清单 files 条目格式非法", 2)
        relative = valid_relative(item.get("path"))
        if relative in declared_files:
            fail(f"清单含重复文件：{relative}", 3)
        size = item.get("size")
        digest = item.get("sha256")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            fail(f"清单文件大小非法：{relative}", 2)
        if not isinstance(digest, str) or len(digest) != 64:
            fail(f"清单文件摘要非法：{relative}", 2)
        declared_files[relative] = item
        total += size
    if manifest.get("fileCount") != len(declared_files) or manifest.get("totalBytes") != total:
        fail("清单文件计数/总字节与实际条目不匹配", 3)

    allowed: set[str] = {"manifest.json", "payload"}
    for relative in declared_dirs:
        allowed.add(f"payload/{relative}")
    for relative in declared_files:
        allowed.add(f"payload/{relative}")
    for name, member in by_name.items():
        if name not in allowed:
            fail(f"归档含清单未声明的额外条目：{name}", 3)
        if member.issym() or member.islnk() or member.ischr() or member.isblk() or member.isfifo():
            fail(f"归档含符号链接或特殊文件：{name}", 3)
        if not (member.isfile() or member.isdir()):
            fail(f"归档含不支持的条目类型：{name}", 3)
    for relative in declared_dirs:
        member = by_name.get(f"payload/{relative}")
        if member is None or not member.isdir():
            fail(f"归档缺少清单声明目录：{relative}", 3)
    for relative, item in declared_files.items():
        member = by_name.get(f"payload/{relative}")
        if member is None or not member.isfile():
            fail(f"归档缺少清单声明文件：{relative}", 3)
        if member.size != int(item["size"]):
            fail(f"归档文件大小与清单不一致：{relative}", 3)

    try:
        restore_dir.mkdir(parents=True, exist_ok=True)
        for relative in declared_dirs:
            safe_restore_target(relative).mkdir(parents=True, exist_ok=True)
        for relative, item in declared_files.items():
            member = by_name[f"payload/{relative}"]
            target = safe_restore_target(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                fail(f"无法读取归档文件：{relative}", 3)
            digest = hashlib.sha256()
            written = 0
            with target.open("wb") as output:
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    output.write(block)
                    digest.update(block)
                    written += len(block)
            if written != int(item["size"]) or digest.hexdigest() != item["sha256"]:
                fail(f"恢复文件内容与清单 SHA-256 不一致：{relative}", 3)
    except SystemExit:
        raise
    except OSError as exc:
        fail(f"写入恢复目录失败：{type(exc).__name__}；请清空 {restore_dir} 后重试", 3)

database_digest = manifest.get("databaseDumpSha256")
if database_digest:
    dump_env = os.environ.get("DATABASE_DUMP", "").strip()
    if not dump_env:
        fail("归档清单绑定了 DATABASE_DUMP，请设置 DATABASE_DUMP 以核对同批次数据库备份", 2)
    dump_path = Path(dump_env).resolve()
    if not dump_path.is_file():
        fail(f"DATABASE_DUMP 不存在或不是普通文件：{dump_path}", 2)
    if sha256_file(dump_path) != database_digest:
        fail("DATABASE_DUMP SHA-256 与文件卷归档清单不一致", 3)

print(
    f"storage_restore_ok files={len(declared_files)} bytes={total} "
    f"target={restore_dir} archive_sha256={sha256_file(archive_path)}"
)
if database_digest:
    print(f"database_dump_verified sha256={database_digest}")
PY
