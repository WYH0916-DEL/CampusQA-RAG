"""真实 PostgreSQL 备份快照并发写入演练；显式执行，不由默认 pytest 收集。

需要 A08_CTR_DATABASE_URL（仅用于推导服务器地址）与 CAMPUSQA_PG_ADMIN_DATABASE_URL。
只重置专用源库 campusqa_g5c_src_test，绝不使用 A08 原测试库作为备份源。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

import asyncpg

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "Backend"
DEPLOY = BACKEND / "platform" / "deploy"
SOURCE_DB = "campusqa_g5c_src_test"
TABLES = ("documents", "document_versions", "chunks", "message_citations")


def plain_dsn(raw: str) -> str:
    return raw.replace("postgresql+asyncpg://", "postgresql://").replace(
        "postgres+asyncpg://", "postgresql://"
    )


def dsn_for_database(raw: str, database: str) -> str:
    parts = urlsplit(plain_dsn(raw))
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


def pg_env(dsn: str, database: str) -> dict[str, str]:
    parts = urlsplit(plain_dsn(dsn))
    env = os.environ.copy()
    env["PGHOST"] = parts.hostname or "127.0.0.1"
    env["PGPORT"] = str(parts.port or 5432)
    env["PGUSER"] = unquote(parts.username or "campusqa_migrate")
    if parts.password is not None:
        env["PGPASSWORD"] = unquote(parts.password)
    env["PGDATABASE"] = database
    env.setdefault("PYTHON_BIN", sys.executable)
    return env


def run(command: list[str], env: dict[str, str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


async def reset_source(source_dsn: str, admin_dsn: str) -> None:
    admin = await asyncpg.connect(admin_dsn, timeout=15)
    try:
        active = await admin.fetchval(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=$1", SOURCE_DB
        )
        if active:
            raise RuntimeError(f"专用源库 {SOURCE_DB} 存在 {active} 个活动会话，拒绝重置")
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname=$1", SOURCE_DB)
        if not exists:
            await admin.execute(f'CREATE DATABASE "{SOURCE_DB}" OWNER campusqa_migrate')
        await admin.execute(f'ALTER DATABASE "{SOURCE_DB}" OWNER TO campusqa_migrate')
    finally:
        await admin.close()

    conn = await asyncpg.connect(source_dsn, timeout=15)
    try:
        await conn.execute("DROP SCHEMA public CASCADE")
        await conn.execute("CREATE SCHEMA public AUTHORIZATION campusqa_migrate")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    finally:
        await conn.close()

    env = os.environ.copy()
    env["CAMPUSQA_MIGRATION_DATABASE_URL"] = source_dsn
    extra_pythonpath = [
        str(BACKEND / "platform" / "src"),
        str(BACKEND / "ctr-client"),
    ]
    if env.get("PYTHONPATH"):
        extra_pythonpath.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(extra_pythonpath)
    result = run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(BACKEND / "alembic.ini"),
            "upgrade",
            "head",
        ],
        env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Alembic 失败 rc={result.returncode}:\n{result.stderr[-3000:]}")
    print("source_migrate_ok revision=head")


async def seed_source(source_dsn: str) -> tuple[int, int, int]:
    conn = await asyncpg.connect(source_dsn, timeout=20)
    try:
        uid = await conn.fetchval(
            "INSERT INTO public.users(username,password_hash,role) "
            "VALUES('g5c_snapshot_writer','synthetic-only','admin') RETURNING id"
        )
        dept = await conn.fetchval(
            "INSERT INTO public.departments(name) VALUES('G5C快照并发测试部门') RETURNING id"
        )
        topic = await conn.fetchval(
            "INSERT INTO public.topics(name) VALUES('G5C快照并发测试主题') RETURNING id"
        )
        for index in range(40):
            title = f"G5C快照基线文档-{index:03d}"
            doc = await conn.fetchval(
                "INSERT INTO public.documents(title,dept_id,topic_id,uploaded_by,status,publish_status) "
                "VALUES($1,$2,$3,$4,'pending','draft') RETURNING id",
                title,
                dept,
                topic,
                uid,
            )
            digest = hashlib.sha256(f"file-{index}".encode()).hexdigest()
            await conn.execute(
                "INSERT INTO public.document_versions("
                "document_id,version_no,created_by,title,dept_id,topic_id,file_name,file_type,"
                "file_size,file_hash,storage_path,status,stage,progress,chunk_count,embedding_model) "
                "VALUES($1,1,$2,$3,$4,$5,$6,'pdf',65536,$7,$8,'ready','completed',100,3,'synthetic-1024')",
                doc,
                uid,
                title,
                dept,
                topic,
                f"snapshot-{index}.pdf",
                digest,
                f"storage/snapshot-{index}.pdf",
            )
            for chunk_index in range(1, 4):
                marker = hashlib.sha256(f"chunk-{index}-{chunk_index}".encode()).hexdigest()
                content = f"{marker} G5C并发快照测试内容 " * 900
                await conn.execute(
                    "INSERT INTO public.chunks("
                    "document_id,version_no,chunk_index,section_title,page_no,page_end,"
                    "char_start,char_end,source_text,content,search_text,token_count,embedding) "
                    "VALUES($1,1,$2,'快照测试',$2,$2,0,$3,$4,$4,'快照测试',100,"
                    "(SELECT ('['||string_agg('0',',')||']')::public.vector "
                    "FROM generate_series(1,1024)))",
                    doc,
                    chunk_index,
                    len(content),
                    content,
                )
        revision = await conn.fetchval("SELECT version_num FROM public.alembic_version")
        if not revision:
            raise RuntimeError("迁移版本为空")
        return uid, dept, topic, str(revision)
    finally:
        await conn.close()


def parse_counts(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, value = line.split("=", 1)
        values[key] = int(value)
    if tuple(values) != TABLES or any(value < 0 for value in values.values()):
        raise AssertionError(f"counts 清单结构异常: {values}")
    return values


async def main() -> None:
    ctr_raw = os.environ["A08_CTR_DATABASE_URL"]
    admin_raw = os.environ["CAMPUSQA_PG_ADMIN_DATABASE_URL"]
    original_db = urlsplit(plain_dsn(ctr_raw)).path.lstrip("/")
    if original_db == SOURCE_DB:
        raise RuntimeError("禁止把 A08 原测试库当作备份源")
    source_dsn = dsn_for_database(ctr_raw, SOURCE_DB)
    admin_dsn = plain_dsn(admin_raw)

    await reset_source(source_dsn, admin_dsn)
    uid, dept, topic, expected_revision = await seed_source(source_dsn)
    print(
        f"seed_ok revision={expected_revision} baseline_documents=40 "
        "baseline_document_versions=40 baseline_chunks=120"
    )

    suffix = secrets.token_hex(4)
    backup_dir = ROOT / "backups" / f"g5c-snapshot-{suffix}"
    target_db = f"campusqa_restore_snapshot_{suffix}"
    backup_script = (DEPLOY / "backup-database.sh").relative_to(ROOT).as_posix()
    verify_script = (DEPLOY / "verify-restore.sh").relative_to(ROOT).as_posix()
    cleanup_script = (DEPLOY / "cleanup-restore.sh").relative_to(ROOT).as_posix()
    sh = os.environ.get("SH_BIN") or shutil.which("sh")
    if not sh:
        raise RuntimeError("找不到 sh，请把 MinGit/usr/bin 加入 PATH")

    guard = run([sh, str(cleanup_script), "campusqa_test"], os.environ.copy())
    print(f"cleanup_guard_nonprefix_rc={guard.returncode}")
    if guard.returncode != 2:
        raise AssertionError(f"非前缀库名未被拒绝: {guard.stdout}{guard.stderr}")

    admin = await asyncpg.connect(admin_dsn, timeout=15)
    try:
        await admin.execute(f'CREATE DATABASE "{target_db}" OWNER campusqa_migrate')
    finally:
        await admin.close()

    stop = asyncio.Event()
    state = {"writes": 0}

    async def concurrent_writer() -> None:
        conn = await asyncpg.connect(source_dsn, timeout=15)
        try:
            sequence = 0
            while not stop.is_set():
                sequence += 1
                await conn.execute(
                    "INSERT INTO public.documents(title,dept_id,topic_id,uploaded_by,status,publish_status) "
                    "VALUES($1,$2,$3,$4,'pending','draft')",
                    f"G5C并发写入-{suffix}-{sequence:06d}",
                    dept,
                    topic,
                    uid,
                )
                state["writes"] += 1
                await asyncio.sleep(0.008)
        finally:
            await conn.close()

    writer_task = asyncio.create_task(concurrent_writer())
    backup_env = pg_env(source_dsn, SOURCE_DB)
    started = time.perf_counter()
    try:
        await asyncio.sleep(0.04)
        backup_result = await asyncio.to_thread(
            run,
            [sh, backup_script, backup_dir.relative_to(ROOT).as_posix()],
            backup_env,
            180,
        )
    finally:
        stop.set()
        await writer_task
    backup_ms = (time.perf_counter() - started) * 1000
    print(f"backup_concurrent_rc={backup_result.returncode} elapsed_ms={backup_ms:.0f} writer_inserts={state['writes']}")
    if backup_result.returncode != 0:
        raise AssertionError(f"并发备份失败:\n{backup_result.stdout}\n{backup_result.stderr[-3000:]}")

    dumps = list(backup_dir.glob("campusqa-*.dump"))
    if len(dumps) != 1:
        raise AssertionError(f"备份 dump 数量异常: {dumps}")
    dump = dumps[0]
    snapshot_counts = parse_counts(Path(str(dump) + ".counts"))

    verify_env = backup_env.copy()
    verify_env.pop("PGDATABASE", None)
    verify_env.pop("EXPECTED_REVISION", None)
    verify_env["RESTORE_DATABASE"] = target_db
    verify_result = await asyncio.to_thread(
        run,
        [sh, verify_script, dump.relative_to(ROOT).as_posix()],
        verify_env,
        180,
    )
    print(f"verify_concurrent_rc={verify_result.returncode}")
    print(verify_result.stdout.strip())
    if verify_result.returncode != 0:
        raise AssertionError(
            f"恢复核验失败:\n{verify_result.stdout}\n{verify_result.stderr[-3000:]}"
        )

    target_dsn = dsn_for_database(source_dsn, target_db)
    target_conn = await asyncpg.connect(target_dsn, timeout=20)
    source_conn = await asyncpg.connect(source_dsn, timeout=20)
    try:
        restored_counts = {
            table: await target_conn.fetchval(f"SELECT count(*) FROM public.{table}")
            for table in TABLES
        }
        source_current_documents = await source_conn.fetchval(
            "SELECT count(*) FROM public.documents"
        )
        source_revision = await source_conn.fetchval(
            "SELECT version_num FROM public.alembic_version"
        )
    finally:
        await source_conn.close()
        await target_conn.close()

    # 迁移头会随项目推进（当前 0014_faqs）；脚本只要求非空并记录/比对本次实际 head，
    # 不再硬编码 0006，否则历史演练脚本会在新主干上误报迁移版本异常。
    assert source_revision == expected_revision
    assert snapshot_counts == restored_counts, (snapshot_counts, restored_counts)
    assert state["writes"] > 0
    assert source_current_documents > snapshot_counts["documents"], (
        source_current_documents,
        snapshot_counts,
    )

    print(
        "snapshot_consistency_ok "
        f"backup_rc={backup_result.returncode} verify_rc={verify_result.returncode} "
        f"snapshot_documents={snapshot_counts['documents']} "
        f"restored_documents={restored_counts['documents']} "
        f"current_source_documents={source_current_documents} "
        f"snapshot_document_versions={snapshot_counts['document_versions']} "
        f"restored_document_versions={restored_counts['document_versions']} "
        f"snapshot_chunks={snapshot_counts['chunks']} "
        f"restored_chunks={restored_counts['chunks']} "
        f"snapshot_citations={snapshot_counts['message_citations']} "
        f"restored_citations={restored_counts['message_citations']} "
        f"target={target_db} dump={dump}"
    )

    # 核心断言已完成。默认不 DROP（受限沙箱可复跑不累积卡顿）；需要时显式开启清理。
    if os.environ.get("G5C_RUN_CLEANUP", "0") == "1":
        admin_db = urlsplit(admin_dsn).path.lstrip("/") or "postgres"
        cleanup_env = pg_env(admin_dsn, admin_db)
        cleanup_env["CLEANUP_TIMEOUT_MS"] = os.environ.get("CLEANUP_TIMEOUT_MS", "30000")
        try:
            cleanup_result = await asyncio.to_thread(
                run,
                [sh, cleanup_script, target_db],
                cleanup_env,
                150,
            )
            print(f"cleanup_script_rc={cleanup_result.returncode}")
            if cleanup_result.stdout.strip():
                print(cleanup_result.stdout.strip())
            if cleanup_result.stderr.strip():
                print(cleanup_result.stderr.strip())
        except subprocess.TimeoutExpired:
            print(f"cleanup_script_timeout=True target={target_db}")
    else:
        print(f"cleanup_script_skipped=True target={target_db} reason=set_G5C_RUN_CLEANUP=1")


if __name__ == "__main__":
    asyncio.run(main())
