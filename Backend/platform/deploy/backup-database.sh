#!/usr/bin/env sh
# CampusQA PostgreSQL 逻辑备份（custom format，保留 owner/权限/扩展/迁移版本）。
# dump 与 .counts 通过 pg_export_snapshot() 固定在同一个 REPEATABLE READ 快照。
# 必需环境：PGHOST/PGDATABASE/PGUSER，以及 PGPASSWORD 或 ~/.pgpass；PGPORT 默认 5432。
set -eu
umask 077

: "${PGHOST:?请设置 PGHOST}"
: "${PGPORT:=5432}"
: "${PGDATABASE:?请设置 PGDATABASE（备份源库）}"
: "${PGUSER:?请设置 PGUSER}"
export PGHOST PGPORT PGDATABASE PGUSER
BACKUP_DIR="${1:-./backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_TIMEOUT_SECONDS="${BACKUP_TIMEOUT_SECONDS:-120}"
export BACKUP_TIMEOUT_SECONDS

if [ -z "${PYTHON_BIN:-}" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="python"
  else
    echo "缺少 Python（可设置 PYTHON_BIN），无法协调同一数据库快照" >&2
    exit 1
  fi
fi

"$PYTHON_BIN" - "$BACKUP_DIR" "$STAMP" <<'PY'
import hashlib
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

backup_dir = Path(sys.argv[1])
stamp = sys.argv[2]
source_db = os.environ["PGDATABASE"]
timeout_seconds = float(os.environ.get("BACKUP_TIMEOUT_SECONDS", "120"))
if timeout_seconds <= 0:
    raise SystemExit("BACKUP_TIMEOUT_SECONDS 必须大于 0")

deadline = time.monotonic() + timeout_seconds
snapshot_proc = None
temporary_paths = []
published_paths = []
error = None


def remaining_time() -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"备份协调超过 BACKUP_TIMEOUT_SECONDS={timeout_seconds:g} 秒")
    return remaining


def close_psql(proc) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None and proc.stdin and not proc.stdin.closed:
            try:
                proc.stdin.write("ROLLBACK;\n")
                proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
        if proc.stdin and not proc.stdin.closed:
            try:
                proc.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass


def start_snapshot():
    proc = subprocess.Popen(
        ["psql", "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1", "-w", "-d", source_db],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    lines = queue.Queue()

    def pump_stdout():
        try:
            for line in proc.stdout:
                lines.put(line.strip())
        except (OSError, ValueError):
            pass
        finally:
            lines.put(None)

    threading.Thread(target=pump_stdout, daemon=True).start()
    try:
        proc.stdin.write("BEGIN ISOLATION LEVEL REPEATABLE READ;\nSELECT pg_export_snapshot();\n")
        proc.stdin.flush()
        snapshot_deadline = min(deadline, time.monotonic() + 120)
        pattern = re.compile(r"[0-9A-Za-z-]{3,200}")
        while True:
            wait_seconds = snapshot_deadline - time.monotonic()
            if wait_seconds <= 0:
                raise TimeoutError("等待 pg_export_snapshot() 超时")
            try:
                line = lines.get(timeout=wait_seconds)
            except queue.Empty as exc:
                raise TimeoutError("等待 pg_export_snapshot() 超时") from exc
            if line is None:
                raise RuntimeError(f"导出快照的 psql 会话提前退出，rc={proc.poll()}")
            if pattern.fullmatch(line) and "-" in line:
                return proc, line
    except BaseException:
        close_psql(proc)
        raise


def run_checked(command, label: str, input_bytes=None) -> bytes:
    result = subprocess.run(
        command,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=remaining_time(),
        check=False,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[-2000:]
        raise RuntimeError(f"{label} 失败 rc={result.returncode}: {detail}")
    return result.stdout


def snapshot_value(snapshot_id: str, query: str) -> str:
    if not re.fullmatch(r"[0-9A-Za-z-]{3,200}", snapshot_id):
        raise RuntimeError("快照 ID 包含不允许的字符")
    sql = (
        "BEGIN ISOLATION LEVEL REPEATABLE READ;\n"
        f"SET TRANSACTION SNAPSHOT '{snapshot_id}';\n"
        f"{query.rstrip(';')};\n"
        "COMMIT;\n"
    ).encode("utf-8")
    output = run_checked(
        [
            "psql",
            "-X",
            "-A",
            "-t",
            "-q",
            "-v",
            "ON_ERROR_STOP=1",
            "-w",
            "-d",
            source_db,
            "-f",
            "-",
        ],
        "同快照计数查询",
        sql,
    ).decode("utf-8", "replace")
    values = [
        line.strip()
        for line in output.splitlines()
        if re.fullmatch(r"[0-9]+", line.strip())
    ]
    if len(values) != 1:
        raise RuntimeError(f"计数查询返回值异常: {output!r}")
    return values[0]


def temporary_path(final_path: Path, suffix: str) -> Path:
    path = final_path.with_name(
        final_path.name + f".tmp.{os.getpid()}.{uuid.uuid4().hex}.{suffix}"
    )
    temporary_paths.append(path)
    return path


try:
    final_dump = backup_dir / f"campusqa-{stamp}.dump"
    if final_dump.exists():
        final_dump = backup_dir / f"campusqa-{stamp}-{uuid.uuid4().hex[:8]}.dump"
    final_list = Path(str(final_dump) + ".list")
    final_sha = Path(str(final_dump) + ".sha256")
    final_counts = Path(str(final_dump) + ".counts")

    snapshot_proc, snapshot_id = start_snapshot()
    tmp_dump = temporary_path(final_dump, "dump")
    run_checked(
        [
            "pg_dump",
            f"--snapshot={snapshot_id}",
            "--format=custom",
            "--compress=6",
            "--no-password",
            "--lock-wait-timeout=30s",
            f"--dbname={source_db}",
            f"--file={tmp_dump}",
        ],
        "pg_dump",
    )

    # pg_dump 和这些计数查询都导入同一 exported snapshot；在此之前绝不关闭导出事务。
    counts = {}
    for table in ("documents", "document_versions", "chunks"):
        counts[table] = snapshot_value(snapshot_id, f"SELECT count(*) FROM public.{table}")
    citations_table = snapshot_value(
        snapshot_id,
        "SELECT count(*) FROM pg_catalog.pg_tables "
        "WHERE schemaname='public' AND tablename='message_citations'",
    )
    counts["message_citations"] = (
        snapshot_value(snapshot_id, "SELECT count(*) FROM public.message_citations")
        if citations_table != "0"
        else "0"
    )
    close_psql(snapshot_proc)
    snapshot_proc = None

    tmp_counts = temporary_path(final_counts, "counts")
    tmp_counts.write_text(
        "".join(f"{key}={counts[key]}\n" for key in (
            "documents", "document_versions", "chunks", "message_citations"
        )),
        encoding="utf-8",
        newline="\n",
    )
    tmp_list = temporary_path(final_list, "list")
    tmp_list.write_bytes(
        run_checked(["pg_restore", "--list", str(tmp_dump)], "pg_restore --list")
    )
    digest = hashlib.sha256()
    with tmp_dump.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    tmp_sha = temporary_path(final_sha, "sha256")
    tmp_sha.write_text(
        f"{digest.hexdigest()}  {final_dump}\n",
        encoding="utf-8",
        newline="\n",
    )

    for temporary, final in (
        (tmp_dump, final_dump),
        (tmp_list, final_list),
        (tmp_sha, final_sha),
        (tmp_counts, final_counts),
    ):
        os.replace(temporary, final)
        published_paths.append(final)
        try:
            os.chmod(final, 0o600)
        except OSError:
            pass
    print(str(final_dump))
except BaseException as exc:
    error = exc
    for path in published_paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
finally:
    close_psql(snapshot_proc)
    for path in temporary_paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

if error is not None:
    print(f"backup_failed: {type(error).__name__}: {error}", file=sys.stderr)
    raise SystemExit(1)
PY
