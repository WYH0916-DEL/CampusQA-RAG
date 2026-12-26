"""向量空间切量治理：状态查询、批次启停、非盲探针、原子切换与一层即时回滚（含运维 CLI）。"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from typing import Any

from campusqa_platform.db import DatabaseUnavailable
from campusqa_shared.rag.embeddings import (
    BgeM3Embedding,
    EmbeddingUnavailableError,
    LocalHashEmbedding,
)

from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.documents.backfill import (
    CUTOVER_ADVISORY_LOCK_KEY,
    SCOPE_S_FROM_WHERE,
)
from app.modules.documents.parsing import vector_literal
from app.modules.documents.service import _db

CUTOVER_SCOPE_FROM = SCOPE_S_FROM_WHERE

SCOPE_COVERAGE_SQL = (
    "SELECT count(*) AS total, "
    "count(*) FILTER (WHERE c.embedding IS NOT NULL AND c.embedding_model = $1::text) "
    "AS main_ready, "
    "count(*) FILTER ("
    "WHERE c.shadow_embedding IS NOT NULL AND c.shadow_embedding_model = $2::text"
    ") AS shadow_ready" + CUTOVER_SCOPE_FROM
)

ACTIVE_BATCH_SQL = (
    "SELECT * FROM public.embedding_rebuild_batches WHERE status IN ('running', 'ready') "
    "ORDER BY id DESC LIMIT 1"
)

SCOPE_SWAP_UPDATE_SQL = """
    WITH updated AS (
        UPDATE public.chunks AS c
        SET embedding = c.shadow_embedding,
            shadow_embedding = c.embedding,
            embedding_model = c.shadow_embedding_model,
            shadow_embedding_model = c.embedding_model,
            updated_at = now()
        WHERE c.id IN (
            SELECT c2.id
            FROM public.chunks AS c2
            JOIN public.document_versions AS v
              ON v.document_id = c2.document_id AND v.version_no = c2.version_no
            JOIN public.documents AS d ON d.id = c2.document_id
            WHERE v.status = 'ready' AND d.publish_status <> 'deleted' AND NOT c2.is_deleted
              AND c2.shadow_embedding IS NOT NULL
              AND c2.shadow_embedding_model = $1::text
        )
        RETURNING 1
    )
    SELECT count(*) FROM updated
"""

ROLLBACK_DIRTY_MARK_SQL = """
    UPDATE public.chunks AS c
    SET embedding = NULL, embedding_model = NULL,
        shadow_embedding = NULL, shadow_embedding_model = NULL,
        updated_at = now()
    WHERE c.id IN (
        SELECT c2.id
        FROM public.chunks AS c2
        JOIN public.document_versions AS v
          ON v.document_id = c2.document_id AND v.version_no = c2.version_no
        JOIN public.documents AS d ON d.id = c2.document_id
        WHERE v.status = 'ready' AND d.publish_status <> 'deleted' AND NOT c2.is_deleted
          AND (c2.shadow_embedding IS NULL OR c2.shadow_embedding_model IS DISTINCT FROM $1::text)
    )
"""


def build_probe_report(
    probe_items: list[tuple[int, list[int]]],
    *,
    source_model_id: str,
    target_model_id: str,
    scope_total: int,
    shadow_ready: int,
    min_doc_recall_at_5: float,
) -> tuple[bool, dict[str, Any]]:
    """由探针期望文档 ID 与命中 Top 文档 ID 列表纯函数计算覆盖率与门禁报告。"""

    count = len(probe_items)
    hit1 = sum(1 for expected, top in probe_items if top and top[0] == expected)
    hit5 = sum(1 for expected, top in probe_items if expected in top[:5])
    recall1 = round(hit1 / count, 6) if count else 0.0
    recall5 = round(hit5 / count, 6) if count else 0.0
    coverage_complete = scope_total > 0 and shadow_ready == scope_total
    passed = (
        coverage_complete
        and count > 0
        and math.isfinite(min_doc_recall_at_5)
        and recall5 >= min_doc_recall_at_5
    )
    report: dict[str, Any] = {
        "coverageComplete": coverage_complete,
        "sourceModelId": source_model_id,
        "targetModelId": target_model_id,
        "scopeTotal": int(scope_total),
        "shadowReady": int(shadow_ready),
        "probeDocCount": count,
        "docRecallAt1": recall1,
        "docRecallAt5": recall5,
        "minDocRecallAt5": float(min_doc_recall_at_5),
        "passed": passed,
        "items": [
            {
                "documentId": int(doc_id),
                "topDocumentIds": [int(x) for x in top[:5]],
                "hitAt1": bool(top and top[0] == doc_id),
                "hitAt5": bool(doc_id in top[:5]),
            }
            for doc_id, top in probe_items
        ],
    }
    return passed, report


async def _audit_space(
    conn: Any, *, actor_id: int | None, action: str, detail: dict[str, Any]
) -> None:
    await conn.execute(
        "INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail) "
        "VALUES ($1, $2, 'embedding_space_state', 1, $3::jsonb)",
        actor_id,
        action,
        json.dumps(detail, ensure_ascii=False, allow_nan=False),
    )


async def _lock_cutover(conn: Any) -> None:
    await conn.execute("SET LOCAL lock_timeout = '10s'")
    await conn.execute("SELECT pg_advisory_xact_lock($1)", CUTOVER_ADVISORY_LOCK_KEY)


def _state_dict(state: Any) -> dict[str, Any]:
    return {
        "activeModelId": str(state["active_model_id"]),
        "standbyModelId": (str(state["standby_model_id"]) if state["standby_model_id"] else None),
        "spaceStatus": str(state["status"]),
        "stateRevision": int(state["revision"]),
    }


async def get_space_status() -> dict[str, Any]:
    async with _db() as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            has_table = await conn.fetchval(
                "SELECT to_regclass('public.embedding_space_state') IS NOT NULL"
            )
            if not has_table:
                return {
                    "migrated": False,
                    "activeModelId": "local-hash-v1",
                    "scope": None,
                }
            state = await conn.fetchrow("SELECT * FROM public.embedding_space_state WHERE id = 1")
            batch = await conn.fetchrow(ACTIVE_BATCH_SQL)
            cov = await conn.fetchrow(
                SCOPE_COVERAGE_SQL, state["active_model_id"], state["standby_model_id"] or ""
            )
    return {
        "migrated": True,
        **_state_dict(state),
        "batch": (
            {
                "id": int(batch["id"]),
                "status": str(batch["status"]),
                "sourceModelId": str(batch["source_model_id"]),
                "targetModelId": str(batch["target_model_id"]),
                "revision": int(batch["revision"]),
            }
            if batch
            else None
        ),
        "scope": {
            "total": int(cov["total"]),
            "mainReady": int(cov["main_ready"]),
            "shadowReady": int(cov["shadow_ready"]),
        },
    }


async def start_space_batch(
    *, target_model: str | None = None, actor_id: int | None = None
) -> dict[str, Any]:
    settings = get_settings()
    model = (target_model or settings.embedding_model).strip()
    if not model or model == LocalHashEmbedding.model_id:
        raise AppError(422, "VALIDATION_ERROR", "目标向量空间必须是非 local-hash 的真实嵌入模型")
    if model != settings.embedding_model.strip() or not settings.embedding_base_url.strip():
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "目标模型与本地配置的嵌入模型/服务地址不一致",
        )

    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await _lock_cutover(conn)
            state = await conn.fetchrow(
                "SELECT * FROM public.embedding_space_state WHERE id = 1 FOR UPDATE"
            )
            if state["status"] != "stable":
                raise AppError(409, "INVALID_TRANSITION", "已有进行中的向量空间迁移，不能重复启动")
            active_batch = await conn.fetchrow(ACTIVE_BATCH_SQL)
            if active_batch is not None:
                raise AppError(409, "CONFLICT", "已存在未结束的重算批次")
            old_model = str(state["active_model_id"])
            if old_model == model:
                raise AppError(409, "INVALID_TRANSITION", "目标模型与当前激活模型相同，无需切换")
            cov = await conn.fetchrow(SCOPE_COVERAGE_SQL, old_model, model)
            total = int(cov["total"])
            await conn.execute(
                "UPDATE public.chunks SET shadow_embedding = NULL, shadow_embedding_model = NULL, "
                "updated_at = now() WHERE shadow_embedding IS NOT NULL"
            )
            batch_id = await conn.fetchval(
                "INSERT INTO public.embedding_rebuild_batches "
                "(source_model_id, target_model_id, status, total_chunks, revision, created_by) "
                "VALUES ($1, $2, 'running', $3, 1, $4) RETURNING id",
                old_model,
                model,
                total,
                actor_id,
            )
            await conn.execute(
                "UPDATE public.embedding_space_state "
                "SET standby_model_id = $1, status = 'building', "
                "revision = revision + 1 WHERE id = 1",
                model,
            )
            await _audit_space(
                conn,
                actor_id=actor_id,
                action="embedding_space.start",
                detail={"batchId": int(batch_id), "fromModelId": old_model, "toModelId": model},
            )
    return {
        "batchId": int(batch_id),
        "sourceModelId": old_model,
        "targetModelId": model,
        "scopeTotal": total,
    }


async def cancel_space_batch(*, actor_id: int | None = None) -> dict[str, Any]:
    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await _lock_cutover(conn)
            state = await conn.fetchrow(
                "SELECT * FROM public.embedding_space_state WHERE id = 1 FOR UPDATE"
            )
            if state["status"] not in ("building", "ready_to_switch"):
                raise AppError(409, "INVALID_TRANSITION", "当前没有可取消的向量空间迁移")
            batch = await conn.fetchrow(ACTIVE_BATCH_SQL)
            if batch is None:
                raise AppError(409, "INVALID_TRANSITION", "缺少活跃重算批次记录")
            await conn.execute(
                "UPDATE public.embedding_rebuild_batches SET status = 'cancelled', "
                "completed_at = now(), revision = revision + 1 WHERE id = $1",
                batch["id"],
            )
            await conn.execute(
                "UPDATE public.embedding_space_state SET status = 'stable', "
                "standby_model_id = NULL, revision = revision + 1 WHERE id = 1"
            )
            await _audit_space(
                conn,
                actor_id=actor_id,
                action="embedding_space.cancel",
                detail={
                    "batchId": int(batch["id"]),
                    "activeModelId": str(state["active_model_id"]),
                },
            )
            cancelled_id = int(batch["id"])
            active_model = str(state["active_model_id"])
    return {"cancelledBatchId": cancelled_id, "activeModelId": active_model}


async def _write_probe_outcome(
    *,
    expected_revision: int,
    passed: bool,
    report: dict[str, Any],
    target_model: str,
    actor_id: int | None,
    min_doc_recall: float,
) -> None:
    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await _lock_cutover(conn)
            batch = await conn.fetchrow(
                "SELECT * FROM public.embedding_rebuild_batches WHERE id = $1 FOR UPDATE",
                report["batchId"],
            )
            if (
                batch is None
                or batch["status"] not in ("running", "ready")
                or int(batch["revision"]) != expected_revision
            ):
                raise AppError(409, "REVISION_CONFLICT", "探针期间批次状态已变化，请重新执行 probe")
            state = await conn.fetchrow(
                "SELECT * FROM public.embedding_space_state WHERE id = 1 FOR UPDATE"
            )
            if state["status"] not in ("building", "ready_to_switch"):
                raise AppError(409, "INVALID_TRANSITION", "空间迁移状态已改变，探针结果作废")
            report_payload = {k: v for k, v in report.items() if k != "batchId"}
            if passed:
                await conn.execute(
                    "UPDATE public.embedding_rebuild_batches SET status = 'ready', "
                    "total_chunks = $2, probe_report = $3::jsonb, revision = revision + 1 "
                    "WHERE id = $1",
                    batch["id"],
                    report["scopeTotal"],
                    json.dumps(report_payload, ensure_ascii=False, allow_nan=False),
                )
                await conn.execute(
                    "UPDATE public.embedding_space_state SET status = 'ready_to_switch', "
                    "revision = revision + 1 WHERE id = 1"
                )
            else:
                await conn.execute(
                    "UPDATE public.embedding_rebuild_batches SET status = 'running', "
                    "total_chunks = $2, probe_report = $3::jsonb, revision = revision + 1 "
                    "WHERE id = $1",
                    batch["id"],
                    report["scopeTotal"],
                    json.dumps(report_payload, ensure_ascii=False, allow_nan=False),
                )
                await conn.execute(
                    "UPDATE public.embedding_space_state SET status = 'building', "
                    "revision = revision + 1 WHERE id = 1"
                )
            await _audit_space(
                conn,
                actor_id=actor_id,
                action="embedding_space.probe",
                detail={
                    "batchId": int(batch["id"]),
                    "passed": passed,
                    "docRecallAt5": report["docRecallAt5"],
                    "minDocRecallAt5": min_doc_recall,
                    "targetModelId": target_model,
                },
            )


async def probe_space_batch(
    *, min_doc_recall_at_5: float = 0.8, actor_id: int | None = None
) -> dict[str, Any]:
    if (
        not math.isfinite(min_doc_recall_at_5)
        or min_doc_recall_at_5 < 0.5
        or min_doc_recall_at_5 > 1.0
    ):
        raise AppError(422, "VALIDATION_ERROR", "min-doc-recall-at-5 必须在 0.5～1.0 之间")

    async with _db() as ro_conn:
        state = await ro_conn.fetchrow("SELECT * FROM public.embedding_space_state WHERE id = 1")
        batch = await ro_conn.fetchrow(ACTIVE_BATCH_SQL)
        if not state or state["status"] not in ("building", "ready_to_switch") or batch is None:
            raise AppError(409, "INVALID_TRANSITION", "当前没有处于构建中的向量空间批次")
        target_model = str(batch["target_model_id"])
        if state["standby_model_id"] != target_model:
            raise AppError(409, "INVALID_TRANSITION", "批次目标空间与备援指针不一致")
        cov = await ro_conn.fetchrow(SCOPE_COVERAGE_SQL, state["active_model_id"], target_model)

    scope_total = int(cov["total"])
    shadow_ready = int(cov["shadow_ready"])
    if scope_total <= 0 or shadow_ready != scope_total:
        _, report = build_probe_report(
            [],
            source_model_id=str(batch["source_model_id"]),
            target_model_id=target_model,
            scope_total=scope_total,
            shadow_ready=shadow_ready,
            min_doc_recall_at_5=min_doc_recall_at_5,
        )
        report["batchId"] = int(batch["id"])
        await _write_probe_outcome(
            expected_revision=int(batch["revision"]),
            passed=False,
            report=report,
            target_model=target_model,
            actor_id=actor_id,
            min_doc_recall=min_doc_recall_at_5,
        )
        raise AppError(409, "NOT_READY", "影子向量尚未覆盖全部范围块，不能通过探针门禁")

    settings = get_settings()
    if target_model != LocalHashEmbedding.model_id and not settings.embedding_base_url.strip():
        raise AppError(503, "UNAVAILABLE", "目标嵌入服务未配置，无法执行探针")
    embedder = BgeM3Embedding(
        model_id=target_model,
        base_url=settings.embedding_base_url,
        api_key=settings.model_service_api_key.get_secret_value().strip() or None,
        timeout_seconds=float(settings.model_service_timeout_seconds),
    )
    doc_rows = await _select_probe_documents()
    if not doc_rows:
        raise AppError(409, "NOT_READY", "已发布当前版本无可用非空标题文档作为公开探针样本")

    try:
        vectors = await embedder.embed_texts([str(r["title"]) for r in doc_rows])
    except EmbeddingUnavailableError:
        raise AppError(503, "UNAVAILABLE", "嵌入推理服务探针调用失败") from None
    probe_items: list[tuple[int, list[int]]] = []
    async with _db(timeout=30.0) as conn:
        async with conn.transaction(isolation="repeatable_read", readonly=True):
            for doc_row, vec in zip(doc_rows, vectors, strict=True):
                rows = await conn.fetch(
                    "SELECT c.document_id FROM public.chunks AS c "
                    "JOIN public.document_versions AS v "
                    "  ON v.document_id = c.document_id AND v.version_no = c.version_no "
                    "JOIN public.documents AS d ON d.id = c.document_id "
                    "WHERE v.status = 'ready' AND d.publish_status <> 'deleted' "
                    "  AND NOT c.is_deleted AND c.shadow_embedding IS NOT NULL "
                    "  AND c.shadow_embedding_model = $1::text "
                    "ORDER BY c.shadow_embedding <=> $2::text::vector ASC, c.id ASC LIMIT 5",
                    target_model,
                    vector_literal(vec),
                )
                probe_items.append(
                    (int(doc_row["document_id"]), [int(r["document_id"]) for r in rows])
                )

    passed, full_report = build_probe_report(
        probe_items,
        source_model_id=str(batch["source_model_id"]),
        target_model_id=target_model,
        scope_total=scope_total,
        shadow_ready=shadow_ready,
        min_doc_recall_at_5=min_doc_recall_at_5,
    )
    full_report["batchId"] = int(batch["id"])
    await _write_probe_outcome(
        expected_revision=int(batch["revision"]),
        passed=passed,
        report=full_report,
        target_model=target_model,
        actor_id=actor_id,
        min_doc_recall=min_doc_recall_at_5,
    )
    return {
        "batchId": int(batch["id"]),
        "passed": passed,
        "docRecallAt5": full_report["docRecallAt5"],
        "docRecallAt1": full_report["docRecallAt1"],
        "minDocRecallAt5": min_doc_recall_at_5,
        "probeDocCount": full_report["probeDocCount"],
    }


async def _select_probe_documents() -> list[Any]:
    async with _db() as conn:
        return await conn.fetch(
            "SELECT document_id, title FROM ("
            "  SELECT d.id AS document_id, v.title AS title, "
            "         ROW_NUMBER() OVER (PARTITION BY d.id ORDER BY c.id ASC) AS rn "
            "  FROM public.chunks AS c "
            "  JOIN public.document_versions AS v "
            "    ON v.document_id = c.document_id AND v.version_no = c.version_no "
            "  JOIN public.documents AS d ON d.id = c.document_id "
            "  WHERE v.status = 'ready' AND d.publish_status = 'published' "
            "    AND d.current_version = v.version_no AND NOT c.is_deleted "
            "    AND v.title IS NOT NULL AND btrim(v.title) <> ''"
            ") AS t WHERE rn = 1 ORDER BY document_id ASC LIMIT 24"
        )


async def switch_space(*, actor_id: int | None = None) -> dict[str, Any]:
    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await _lock_cutover(conn)
            state = await conn.fetchrow(
                "SELECT * FROM public.embedding_space_state WHERE id = 1 FOR UPDATE"
            )
            if state["status"] != "ready_to_switch" or not state["standby_model_id"]:
                raise AppError(
                    409, "INVALID_TRANSITION", "仅探针达标后的状态允许执行切换"
                )
            batch = await conn.fetchrow(ACTIVE_BATCH_SQL)
            if batch is None or batch["status"] != "ready":
                raise AppError(409, "INVALID_TRANSITION", "重算批次未达到 ready 状态")
            old_model = str(state["active_model_id"])
            new_model = str(state["standby_model_id"])
            if (
                str(batch["source_model_id"]) != old_model
                or str(batch["target_model_id"]) != new_model
            ):
                raise AppError(409, "CONFLICT", "批次模型范围与激活空间不一致")
            cov = await conn.fetchrow(SCOPE_COVERAGE_SQL, old_model, new_model)
            total = int(cov["total"])
            if total <= 0 or int(cov["shadow_ready"]) != total:
                raise AppError(409, "NOT_READY", "范围影子向量覆盖不完整，禁止原子切换")

            swapped = int(await conn.fetchval(SCOPE_SWAP_UPDATE_SQL, new_model))
            await conn.execute(
                "UPDATE public.embedding_space_state SET active_model_id = standby_model_id, "
                "standby_model_id = $1, status = 'stable', revision = revision + 1 WHERE id = 1",
                old_model,
            )
            await conn.execute(
                "UPDATE public.embedding_rebuild_batches SET status = 'completed', "
                "completed_at = now(), total_chunks = $2, "
                "probe_report = probe_report || $3::jsonb, revision = revision + 1 WHERE id = $1",
                batch["id"],
                swapped,
                json.dumps({"switchedScopeCount": swapped}, ensure_ascii=False),
            )
            await _audit_space(
                conn,
                actor_id=actor_id,
                action="embedding_space.switch",
                detail={
                    "batchId": int(batch["id"]),
                    "fromModelId": old_model,
                    "toModelId": new_model,
                    "swappedCount": swapped,
                },
            )
    return {
        "batchId": int(batch["id"]),
        "fromModelId": old_model,
        "toModelId": new_model,
        "swappedCount": swapped,
    }


async def rollback_space(*, actor_id: int | None = None) -> dict[str, Any]:
    async with _db(timeout=30.0) as conn:
        async with conn.transaction():
            await _lock_cutover(conn)
            state = await conn.fetchrow(
                "SELECT * FROM public.embedding_space_state WHERE id = 1 FOR UPDATE"
            )
            if state["status"] != "stable" or not state["standby_model_id"]:
                raise AppError(409, "INVALID_TRANSITION", "当前无可用的一层即时回滚备援空间")
            last_batch = await conn.fetchrow(
                "SELECT * FROM public.embedding_rebuild_batches WHERE status = 'completed' "
                "ORDER BY completed_at DESC NULLS LAST, id DESC LIMIT 1"
            )
            old_active = str(state["active_model_id"])
            rollback_to = str(state["standby_model_id"])
            if (
                last_batch is None
                or str(last_batch["target_model_id"]) != old_active
                or str(last_batch["source_model_id"]) != rollback_to
            ):
                raise AppError(409, "INVALID_TRANSITION", "备援空间与最近一次完成切换方向不匹配")

            # 先清掉影子非备援空间的不完备行，再对剩余行做互换，避免已换回主列的行被误清。
            await conn.execute(ROLLBACK_DIRTY_MARK_SQL, rollback_to)
            swapped = int(await conn.fetchval(SCOPE_SWAP_UPDATE_SQL, rollback_to))
            dirty_rows = await conn.fetch(
                "SELECT DISTINCT c.document_id, c.version_no "
                + CUTOVER_SCOPE_FROM
                + " AND c.embedding IS NULL",
            )
            for r in dirty_rows:
                await conn.execute(
                    "UPDATE public.document_versions SET stage = 'indexing', updated_at = now() "
                    "WHERE document_id = $1 AND version_no = $2 AND status = 'ready'",
                    r["document_id"],
                    r["version_no"],
                )
            await conn.execute(
                "UPDATE public.embedding_space_state SET active_model_id = $1, "
                "standby_model_id = NULL, status = 'stable', revision = revision + 1 WHERE id = 1",
                rollback_to,
            )
            await _audit_space(
                conn,
                actor_id=actor_id,
                action="embedding_space.rollback",
                detail={
                    "fromModelId": old_active,
                    "toModelId": rollback_to,
                    "swappedCount": swapped,
                    "reindexPendingCount": len(dirty_rows),
                },
            )
    return {
        "rolledBackFrom": old_active,
        "rolledBackTo": rollback_to,
        "swappedCount": swapped,
        "reindexPendingCount": len(dirty_rows),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="BGE-M3 向量空间切换与回滚运维工具")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status")
    p_start = sub.add_parser("start")
    p_start.add_argument("--model", default=None)
    p_start.add_argument("--actor-id", type=int, default=None)
    for name in ("cancel", "switch", "rollback"):
        p = sub.add_parser(name)
        p.add_argument("--actor-id", type=int, default=None)
    p_probe = sub.add_parser("probe")
    p_probe.add_argument("--min-doc-recall-at-5", type=float, default=0.8)
    p_probe.add_argument("--actor-id", type=int, default=None)
    return parser


async def _run_cli(args: argparse.Namespace) -> dict[str, Any]:
    if args.command == "status":
        return await get_space_status()
    if args.command == "start":
        return await start_space_batch(target_model=args.model, actor_id=args.actor_id)
    if args.command == "cancel":
        return await cancel_space_batch(actor_id=args.actor_id)
    if args.command == "probe":
        return await probe_space_batch(
            min_doc_recall_at_5=args.min_doc_recall_at_5, actor_id=args.actor_id
        )
    if args.command == "switch":
        return await switch_space(actor_id=args.actor_id)
    if args.command == "rollback":
        return await rollback_space(actor_id=args.actor_id)
    raise AppError(422, "VALIDATION_ERROR", "未知子命令")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(_run_cli(args))
    except AppError as exc:
        payload = {"ok": False, "code": exc.code, "message": exc.message}
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 2
    except DatabaseUnavailable:
        print(
            json.dumps(
                {"ok": False, "code": "UNAVAILABLE", "message": "数据库暂不可用"},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 3
    except Exception as exc:  # noqa: BLE001 - Settings 配置校验等启动错误不回显敏感输入
        print(
            json.dumps(
                {"ok": False, "code": "CONFIG_OR_RUNTIME_ERROR", "type": type(exc).__name__},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 3
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0 if result.get("passed", True) else 2


if __name__ == "__main__":
    raise SystemExit(main())
