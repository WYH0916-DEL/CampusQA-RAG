"""事务外向量回填 Worker：主空间脏块补齐与切换批次影子向量预重算。"""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import get_settings
from app.modules.documents.parsing import embed_texts_async, vector_literal
from app.modules.documents.service import _db, load_active_model_id

logger = logging.getLogger(__name__)

CUTOVER_ADVISORY_LOCK_KEY = 741905227
DEFAULT_BACKFILL_BATCH_SIZE = 128

SCOPE_S_FROM_WHERE = """
    FROM public.chunks AS c
    JOIN public.document_versions AS v
      ON v.document_id = c.document_id AND v.version_no = c.version_no
    JOIN public.documents AS d ON d.id = c.document_id
    WHERE v.status = 'ready' AND d.publish_status <> 'deleted' AND NOT c.is_deleted
"""

MAIN_DIRTY_SELECT_SQL = (
    "SELECT c.id, c.document_id, c.version_no, c.content, md5(c.content) AS content_hash"
    + SCOPE_S_FROM_WHERE
    + " AND (c.embedding IS NULL OR c.embedding_model IS DISTINCT FROM $1::text)"
    " ORDER BY c.id ASC LIMIT $2::integer"
)

MAIN_VECTOR_WRITE_SQL = """
    UPDATE public.chunks AS c
    SET embedding = u.vec::text::vector,
        embedding_model = u.model,
        updated_at = now()
    FROM unnest($1::bigint[], $2::text[], $3::text[], $4::text[])
         AS u(id, vec, model, content_hash)
    WHERE c.id = u.id
      AND NOT c.is_deleted
      AND md5(c.content) = u.content_hash
"""

VERSION_MODEL_SYNC_SQL = """
    UPDATE public.document_versions AS v
    SET embedding_model = $3, stage = 'ready', updated_at = now()
    WHERE v.document_id = $1 AND v.version_no = $2 AND v.status = 'ready'
      AND EXISTS (
          SELECT 1 FROM public.chunks c
          WHERE c.document_id = $1 AND c.version_no = $2 AND NOT c.is_deleted
      )
      AND NOT EXISTS (
          SELECT 1 FROM public.chunks c
          WHERE c.document_id = $1 AND c.version_no = $2 AND NOT c.is_deleted
            AND (c.embedding IS NULL OR c.embedding_model IS DISTINCT FROM $3)
      )
"""

SHADOW_DIRTY_SELECT_SQL = (
    "SELECT c.id, c.document_id, c.version_no, c.content, md5(c.content) AS content_hash"
    + SCOPE_S_FROM_WHERE
    + " AND (c.shadow_embedding IS NULL OR c.shadow_embedding_model IS DISTINCT FROM $1::text)"
    " ORDER BY c.id ASC LIMIT $2::integer"
)

SHADOW_VECTOR_WRITE_SQL = """
    UPDATE public.chunks AS c
    SET shadow_embedding = u.vec::text::vector,
        shadow_embedding_model = u.model,
        updated_at = now()
    FROM unnest($1::bigint[], $2::text[], $3::text[], $4::text[])
         AS u(id, vec, model, content_hash)
    WHERE c.id = u.id
      AND NOT c.is_deleted
      AND md5(c.content) = u.content_hash
      AND (c.shadow_embedding IS NULL OR c.shadow_embedding_model IS DISTINCT FROM u.model)
"""

SCOPE_SHADOW_COVERAGE_SQL = (
    "SELECT count(*) AS total, count(*) FILTER ("
    "WHERE c.shadow_embedding IS NOT NULL AND c.shadow_embedding_model = $1::text"
    ") AS shadow_ready"
    + SCOPE_S_FROM_WHERE
)


def _vector_arrays(vectors: list[list[float]]) -> list[str]:
    return [vector_literal(v) for v in vectors]


async def process_main_embedding_backfill_once(
    batch_size: int = DEFAULT_BACKFILL_BATCH_SIZE, *, settings: Any | None = None
) -> bool:
    """按 DB 激活空间为主空间 Scope S 脏块回填向量（HTTP 在事务与咨询锁之外）。"""

    settings = settings or get_settings()
    size = max(1, min(int(batch_size), 512))
    async with _db() as ro_conn:
        target_model = await load_active_model_id(ro_conn)
        rows = await ro_conn.fetch(MAIN_DIRTY_SELECT_SQL, target_model, size)
    if not rows:
        return False

    try:
        vectors = await embed_texts_async(
            [str(r["content"]) for r in rows], settings, model_id=target_model
        )
    except Exception as exc:  # noqa: BLE001 - 推理失败保留脏行下轮重试，不写假向量
        logger.warning(
            "main embedding backfill deferred count=%s type=%s", len(rows), type(exc).__name__
        )
        return False
    if len(vectors) != len(rows):
        logger.warning("main embedding backfill vector count mismatch count=%s", len(rows))
        return False

    ids = [int(r["id"]) for r in rows]
    hashes = [str(r["content_hash"]) for r in rows]
    pairs = sorted({(int(r["document_id"]), int(r["version_no"])) for r in rows})
    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", CUTOVER_ADVISORY_LOCK_KEY)
            await conn.execute("SET LOCAL lock_timeout = '10s'")
            models = [target_model] * len(rows)
            await conn.execute(
                MAIN_VECTOR_WRITE_SQL, ids, _vector_arrays(vectors), models, hashes
            )
            for doc_id, version_no in pairs:
                await conn.execute(VERSION_MODEL_SYNC_SQL, doc_id, version_no, target_model)
    return True


async def process_shadow_embedding_backfill_once(
    batch_size: int = DEFAULT_BACKFILL_BATCH_SIZE, *, settings: Any | None = None
) -> bool:
    """为进行中的切换批次预重算影子列向量（锁内复核目标空间，绝不触碰主列向量）。"""

    settings = settings or get_settings()
    size = max(1, min(int(batch_size), 512))
    async with _db() as ro_conn:
        has_state_table = await ro_conn.fetchval(
            "SELECT to_regclass('public.embedding_space_state') IS NOT NULL"
        )
        if not has_state_table:
            return False
        state = await ro_conn.fetchrow(
            "SELECT active_model_id, standby_model_id, status FROM public.embedding_space_state "
            "WHERE id = 1"
        )
        if not state or state["status"] not in ("building", "ready_to_switch"):
            return False
        target_model = state["standby_model_id"]
        if not target_model or target_model == state["active_model_id"]:
            return False
        rows = await ro_conn.fetch(SHADOW_DIRTY_SELECT_SQL, target_model, size)
    if not rows:
        return False

    try:
        vectors = await embed_texts_async(
            [str(r["content"]) for r in rows], settings, model_id=target_model
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "shadow embedding backfill deferred count=%s type=%s", len(rows), type(exc).__name__
        )
        return False
    if len(vectors) != len(rows):
        return False

    ids = [int(r["id"]) for r in rows]
    hashes = [str(r["content_hash"]) for r in rows]
    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock($1)", CUTOVER_ADVISORY_LOCK_KEY)
            await conn.execute("SET LOCAL lock_timeout = '10s'")
            current = await conn.fetchrow(
                "SELECT standby_model_id, status FROM public.embedding_space_state WHERE id = 1"
            )
            if (
                not current
                or current["standby_model_id"] != target_model
                or current["status"] not in ("building", "ready_to_switch")
            ):
                return False
            models = [target_model] * len(rows)
            await conn.execute(
                SHADOW_VECTOR_WRITE_SQL, ids, _vector_arrays(vectors), models, hashes
            )
            cov = await conn.fetchrow(SCOPE_SHADOW_COVERAGE_SQL, target_model)
            total = int(cov["total"])
            remaining_dirty = total - int(cov["shadow_ready"])
            if remaining_dirty > 0:
                await conn.execute(
                    "UPDATE public.embedding_rebuild_batches SET status = 'running', "
                    "total_chunks = $1, revision = revision + 1 "
                    "WHERE status IN ('running', 'ready')",
                    total,
                )
                await conn.execute(
                    "UPDATE public.embedding_space_state SET status = 'building', "
                    "revision = revision + 1 WHERE id = 1"
                )
            else:
                await conn.execute(
                    "UPDATE public.embedding_rebuild_batches SET total_chunks = $1, "
                    "revision = revision + 1 WHERE status = 'running'",
                    total,
                )
    return True
