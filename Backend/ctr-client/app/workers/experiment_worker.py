"""A13 对照实验后台执行 Worker：持久 queued 明细领取、租约心跳、失联回收与 CAS 收尾。"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from campusqa_shared.rag.model_ports import build_embedding_port, build_rerank_port
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.modules.experiments.repository import ExperimentExecutionStore
from app.modules.experiments.runner import (
    ActiveExperimentRegistry,
    ExperimentArmRunner,
    PostgresArmSearcher,
    arm_spec_from_frozen,
)

logger = logging.getLogger(__name__)


async def _heartbeat_loop(
    store: ExperimentExecutionStore,
    *,
    item_id: int,
    lease_owner: str,
    lease_seconds: float,
    cancel_event: asyncio.Event,
    interval_seconds: float | None = None,
) -> None:
    interval = interval_seconds or max(1.0, float(lease_seconds) / 6.0)
    while True:
        await asyncio.sleep(interval)
        try:
            ok = await store.renew_lease(
                item_id=item_id,
                lease_owner=lease_owner,
                lease_seconds=lease_seconds,
            )
        except Exception as exc:
            logger.warning("experiment heartbeat store error type=%s", type(exc).__name__)
            cancel_event.set()
            return
        if not ok:
            cancel_event.set()
            return


async def _execute_claimed_item(
    item: dict[str, Any],
    *,
    store: ExperimentExecutionStore,
    runner: ExperimentArmRunner,
    registry: ActiveExperimentRegistry,
    lease_seconds: float,
    request_id_prefix: str,
) -> bool:
    item_id = int(item["id"])
    run_id = int(item["run_id"])
    lease_owner = str(item["lease_owner"])

    ctx = await store.get_item_execution_context(item_id=item_id, lease_owner=lease_owner)
    if ctx is None:
        return False

    cancel_event = registry.register(item_id, lease_owner)
    hb_task = asyncio.create_task(
        _heartbeat_loop(
            store,
            item_id=item_id,
            lease_owner=lease_owner,
            lease_seconds=lease_seconds,
            cancel_event=cancel_event,
        ),
        name=f"experiment-hb-{item_id}",
    )
    try:
        frozen = ctx["frozen_spec"]
        group_code = str(ctx["group_code"])
        arm_spec = arm_spec_from_frozen(frozen, group_code)
        if arm_spec is not None:
            result = await runner.run_one(
                question=str(ctx["question"]),
                arm_spec=arm_spec,
                frozen=frozen,
                cancel_event=cancel_event,
                request_id=f"{request_id_prefix}-{item_id}",
            )
        else:
            result = await runner.run_one(
                question=str(ctx["question"]),
                group_code=group_code,
                frozen=frozen,
                cancel_event=cancel_event,
                request_id=f"{request_id_prefix}-{item_id}",
            )
    finally:
        hb_task.cancel()
        await asyncio.gather(hb_task, return_exceptions=True)
        registry.unregister(item_id, lease_owner)

    citations_json = json.dumps(
        result.citations_snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    metrics_json = json.dumps(
        result.stage_metrics, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )
    return await store.finalize_item(
        item_id=item_id,
        run_id=run_id,
        lease_owner=lease_owner,
        success=result.success,
        outcome=result.outcome if result.success else None,
        visible_answer=result.visible_answer,
        error_code=result.error_code,
        citations_snapshot_json=citations_json,
        stage_metrics_json=metrics_json,
        request_id=f"{request_id_prefix}-{item_id}",
    )


async def run_experiment_worker_once(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    registry: ActiveExperimentRegistry | None = None,
    embedder: Any | None = None,
    reranker: Any | None = None,
    llm_transport: Any | None = None,
    router_factory: Any | None = None,
    lease_seconds: float | None = None,
    concurrency: int | None = None,
) -> int:
    """单步执行一批后台任务（供后台循环调用，也供测试无定时器依赖地确定性推进）。"""

    store = ExperimentExecutionStore(session_factory)
    await store.reap_expired_items(limit=20)
    runner = ExperimentArmRunner(
        PostgresArmSearcher(session_factory),
        settings,
        embedder=embedder if embedder is not None else build_embedding_port(settings),
        reranker=reranker if reranker is not None else build_rerank_port(settings),
        llm_transport=llm_transport,
        router_factory=router_factory,
    )
    reg = registry or ActiveExperimentRegistry()
    slots = max(1, min(int(concurrency or settings.experiment_item_concurrency), 4))
    lease = float(lease_seconds or settings.experiment_lease_seconds)

    claimed = await store.claim_queued_items(limit=slots, lease_seconds=lease)
    if not claimed:
        return 0
    tasks = [
        _execute_claimed_item(
            item,
            store=store,
            runner=runner,
            registry=reg,
            lease_seconds=lease,
            request_id_prefix="exp-worker",
        )
        for item in claimed
    ]
    outcomes = await asyncio.gather(*tasks, return_exceptions=True)
    for outcome in outcomes:
        if isinstance(outcome, asyncio.CancelledError):
            raise outcome
        if isinstance(outcome, Exception):
            logger.warning("experiment worker item task failed type=%s", type(outcome).__name__)
    return len(claimed)


# 设计文档兼容别名（测试可用任一命名调用单步推进）。
process_next_experiment_items = run_experiment_worker_once


async def experiment_worker_loop(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings | None = None,
    *,
    wakeup: asyncio.Event | None = None,
    registry: ActiveExperimentRegistry | None = None,
) -> None:
    """常驻后台循环：DB queued 为持久任务源，进程重启后继续消费未执行项。"""

    cfg = settings or get_settings()
    poll = float(cfg.experiment_worker_poll_seconds)
    reg = registry or ActiveExperimentRegistry()
    while True:
        try:
            processed = await run_experiment_worker_once(session_factory, cfg, registry=reg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("experiment worker loop round failed type=%s", type(exc).__name__)
            processed = 0
        if processed > 0:
            # 立即检查是否还有下一批可领取项，避免空睡延长批次完成时间。
            await asyncio.sleep(0.05)
            continue
        if wakeup is not None:
            wakeup.clear()
            try:
                async with asyncio.timeout(poll):
                    await wakeup.wait()
            except TimeoutError:
                pass
        else:
            await asyncio.sleep(poll)
