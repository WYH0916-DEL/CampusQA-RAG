"""G5-C 隔离全栈备份/恢复演练：实际公开 PDF 文件卷 + PostgreSQL 数据库同批次绑定。

显式执行，不由默认 pytest 收集。使用专用源库 campusqa_g5c_fullstack_test，
不连接共享/生产库；需要 A08_CTR_DATABASE_URL（仅推导服务器地址）、
CAMPUSQA_PG_ADMIN_DATABASE_URL、SH_BIN/PYTHON_BIN 与 PG 客户端工具。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

import asyncpg

THIS = Path(__file__).resolve().parent
sys.path.insert(0, str(THIS))
import test_backup_snapshot as snap  # noqa: E402
import test_file_volume_backup as fvol  # noqa: E402

ROOT = snap.ROOT
SOURCE_DB = "campusqa_g5c_fullstack_test"
CORPUS_FILES = ROOT / "docs" / "corpus" / "dgut-official" / "files"
TABLES = ("documents", "document_versions", "chunks", "message_citations")


async def seed_source(source_dsn: str, file_root: Path) -> tuple[str, list[Path]]:
    pdfs = sorted(CORPUS_FILES.rglob("*.pdf"))[:3]
    if len(pdfs) < 3:
        raise RuntimeError("公开语料 PDF 不足 3 份")
    copied: list[Path] = []
    for index, source_pdf in enumerate(pdfs):
        relative = Path("documents") / "2026" / f"sample-{index:02d}.pdf"
        destination = file_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_pdf, destination)
        copied.append(relative)
    conn = await asyncpg.connect(source_dsn, timeout=20)
    try:
        uid = await conn.fetchval(
            "INSERT INTO public.users(username,password_hash,role) "
            "VALUES('g5c_fullstack_writer','synthetic-only','admin') RETURNING id"
        )
        dept = await conn.fetchval(
            "INSERT INTO public.departments(name) VALUES('G5C全栈演练部门') RETURNING id"
        )
        topic = await conn.fetchval(
            "INSERT INTO public.topics(name) VALUES('G5C全栈演练主题') RETURNING id"
        )
        for index, (source_pdf, relative) in enumerate(zip(pdfs, copied, strict=True)):
            payload = (file_root / relative).read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            title = f"G5C全栈演练-{source_pdf.stem[:40]}"
            doc = await conn.fetchval(
                "INSERT INTO public.documents(title,dept_id,topic_id,uploaded_by,status,publish_status) "
                "VALUES($1,$2,$3,$4,'pending','draft') RETURNING id",
                title,
                dept,
                topic,
                uid,
            )
            await conn.execute(
                "INSERT INTO public.document_versions("
                "document_id,version_no,created_by,title,dept_id,topic_id,file_name,file_type,"
                "file_size,file_hash,storage_path,status,stage,progress,chunk_count,embedding_model) "
                "VALUES($1,1,$2,$3,$4,$5,$6,'pdf',$7,$8,$9,'ready','completed',100,2,'local-hash-v1')",
                doc,
                uid,
                title,
                dept,
                topic,
                source_pdf.name,
                len(payload),
                digest,
                relative.as_posix(),
            )
            for chunk_index in range(1, 3):
                content = (
                    f"G5C全栈隔离演练引用片段 document={index} chunk={chunk_index} "
                    f"source={source_pdf.name[:60]}"
                )
                await conn.execute(
                    "INSERT INTO public.chunks("
                    "document_id,version_no,chunk_index,section_title,page_no,page_end,"
                    "char_start,char_end,source_text,content,search_text,token_count,embedding) "
                    "VALUES($1,1,$2,'全栈演练',$2,$2,0,$3,$4,$4,'全栈演练',100,"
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
        return str(revision), copied
    finally:
        await conn.close()


async def main() -> int:
    ctr_raw = os.environ["A08_CTR_DATABASE_URL"]
    admin_raw = os.environ["CAMPUSQA_PG_ADMIN_DATABASE_URL"]
    from urllib.parse import urlsplit

    original_db = urlsplit(snap.plain_dsn(ctr_raw)).path.lstrip("/")
    if original_db == SOURCE_DB:
        raise RuntimeError("禁止把 A08 原测试库当作演练源库")
    source_dsn = snap.dsn_for_database(ctr_raw, SOURCE_DB)
    admin_dsn = snap.plain_dsn(admin_raw)
    snap.SOURCE_DB = SOURCE_DB
    await snap.reset_source(source_dsn, admin_dsn)
    print(f"source_migrate_ok source_db={SOURCE_DB}")

    with tempfile.TemporaryDirectory(
        prefix="campusqa-g5c-fullstack-", ignore_cleanup_errors=True
    ) as temp:
        temp_root = Path(temp)
        file_root = temp_root / "storage"
        file_root.mkdir(parents=True)
        revision, copied = await seed_source(source_dsn, file_root)
        print(
            f"seed_ok revision={revision} documents={len(copied)} "
            f"files={len(copied)} bytes={sum((file_root / p).stat().st_size for p in copied)}"
        )

        suffix = secrets.token_hex(4)
        backup_dir = ROOT / "backups" / f"g5c-fullstack-{suffix}"
        sh = fvol._sh()
        backup_env = snap.pg_env(source_dsn, SOURCE_DB)
        backup_result = await asyncio.to_thread(
            snap.run,
            [sh, "Backend/platform/deploy/backup-database.sh", backup_dir.relative_to(ROOT).as_posix()],
            backup_env,
            180,
        )
        if backup_result.returncode != 0:
            raise AssertionError(f"DB 备份失败:\n{backup_result.stdout}\n{backup_result.stderr[-3000:]}")
        dumps = list(backup_dir.glob("campusqa-*.dump"))
        if len(dumps) != 1:
            raise AssertionError(f"dump 数量异常: {dumps}")
        dump = dumps[0]
        counts = snap.parse_counts(Path(str(dump) + ".counts"))
        print(f"backup_ok rc=0 dump={dump.relative_to(ROOT).as_posix()} counts={counts}")

        storage_env = {"FILE_ROOT": str(file_root), "DATABASE_DUMP": str(dump)}
        storage_backup = fvol._run("backup-storage.sh", [str(backup_dir)], storage_env)
        print("storage_backup_rc=", storage_backup.returncode)
        print(storage_backup.stdout.strip())
        if storage_backup.returncode != 0:
            raise AssertionError(f"文件卷备份失败:\n{storage_backup.stderr}")
        archives = sorted(backup_dir.glob("campusqa-storage-*.tar"))
        if len(archives) != 1:
            raise AssertionError(f"storage archive 数量异常: {archives}")
        archive = archives[0]
        assert "files=3" in storage_backup.stdout and "database_dump_bound" in storage_backup.stdout

        target_db = f"campusqa_restore_fullstack_{suffix}"
        admin = await asyncpg.connect(admin_dsn, timeout=15)
        try:
            await admin.execute(f'CREATE DATABASE "{target_db}" OWNER campusqa_migrate')
        finally:
            await admin.close()
        verify_env = backup_env.copy()
        verify_env.pop("PGDATABASE", None)
        verify_env.pop("EXPECTED_REVISION", None)
        verify_env["RESTORE_DATABASE"] = target_db
        verify_result = await asyncio.to_thread(
            snap.run,
            [sh, "Backend/platform/deploy/verify-restore.sh", dump.relative_to(ROOT).as_posix()],
            verify_env,
            180,
        )
        print("db_verify_rc=", verify_result.returncode)
        print(verify_result.stdout.strip())
        if verify_result.returncode != 0:
            raise AssertionError(f"DB 恢复核验失败:\n{verify_result.stdout}\n{verify_result.stderr[-3000:]}")

        restore_dir = temp_root / "restore"
        storage_verify = fvol._run(
            "verify-storage-restore.sh", [str(archive), str(restore_dir)], storage_env
        )
        print("storage_verify_rc=", storage_verify.returncode)
        print(storage_verify.stdout.strip())
        if storage_verify.returncode != 0:
            raise AssertionError(f"文件卷恢复核验失败:\n{storage_verify.stderr}")
        source_files = sorted(p.relative_to(file_root) for p in file_root.rglob("*") if p.is_file())
        restored_files = sorted(
            p.relative_to(restore_dir) for p in restore_dir.rglob("*") if p.is_file()
        )
        if restored_files != source_files:
            raise AssertionError(f"恢复文件集合不一致: {source_files} != {restored_files}")
        for relative in source_files:
            if (file_root / relative).read_bytes() != (restore_dir / relative).read_bytes():
                raise AssertionError(f"恢复文件字节不一致: {relative}")
        print(
            f"file_bytes_match=True files={len(restored_files)} "
            f"bytes={sum((restore_dir / p).stat().st_size for p in restored_files)}"
        )

        bad_dump = temp_root / "tampered.dump"
        bad_dump.write_bytes(b"tampered database dump for pairing rejection\n")
        mismatch = fvol._run(
            "verify-storage-restore.sh",
            [str(archive), str(temp_root / "restore-bad-dump")],
            {**storage_env, "DATABASE_DUMP": str(bad_dump)},
        )
        print("dump_mismatch_rc=", mismatch.returncode)
        if mismatch.returncode != 3 or "DATABASE_DUMP SHA-256" not in mismatch.stderr:
            raise AssertionError(f"错误 dump 未按清单哈希拒绝: rc={mismatch.returncode} err={mismatch.stderr}")

        target_dsn = snap.dsn_for_database(source_dsn, target_db)
        target_conn = await asyncpg.connect(target_dsn, timeout=20)
        try:
            restored_counts = {
                table: int(await target_conn.fetchval(f"SELECT count(*) FROM public.{table}"))
                for table in TABLES
            }
            restored_revision = await target_conn.fetchval(
                "SELECT version_num FROM public.alembic_version"
            )
        finally:
            await target_conn.close()
        if restored_counts != counts or restored_revision != revision:
            raise AssertionError(
                f"恢复库不一致 counts={restored_counts} expected={counts} "
                f"revision={restored_revision} expected={revision}"
            )
        print(
            "fullstack_restore_ok "
            f"revision={revision} db_counts={restored_counts} files={len(copied)} "
            f"archive={archive.relative_to(ROOT).as_posix()} target={target_db} "
            "bound_dump_sha256=True"
        )
        print(f"cleanup_skipped=True target={target_db} note=set_G5C_RUN_CLEANUP=1")
    print("fullstack_backup_restore_test_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
