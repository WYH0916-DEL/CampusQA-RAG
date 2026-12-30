"""FR-A13 实验应用服务：业务编排、领域异常映射、DTO 白名单组装。"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from campusqa_shared.rag.embeddings import EMBEDDING_DIMENSION
from campusqa_shared.rag.frame import classify_topic_name
from campusqa_shared.rag.model_ports import configured_embedding_model_id

from app.core.config import Settings
from app.core.errors import AppError
from app.modules.experiments.constants import (
    BLIND_NOTICE,
    DETAIL_NOTICE,
    INPUT_TOKEN_BUDGET_PER_CALL,
)
from app.modules.experiments.errors import (
    ExperimentDomainError,
    ExperimentStoreError,
    IdempotentReplaySignal,
)
from app.modules.experiments.freeze import compute_create_request_hash
from app.modules.experiments.mapper import (
    is_group_masked,
    project_frozen_spec,
    project_item,
    project_rating,
    project_rerun_info,
    project_summary,
)
from app.modules.experiments.repository import (
    CreateResult,
    PostgresExperimentRepository,
)
from app.modules.experiments.schemas import (
    CurrentSnapshotOut,
    CustomArmOut,
    ExperimentAcceptedOut,
    ExperimentCancelOut,
    ExperimentCreateRequest,
    ExperimentDetailOut,
    ExperimentListOut,
    ExperimentRuntimeDefaultsOut,
    RatingCreateRequest,
    RatingOut,
)
from app.modules.experiments.validation import (
    parse_path_run_id,
    parse_query_created_by,
)

_VALID_STATUSES = {"queued", "running", "succeeded", "partial_failed", "failed", "cancelled"}
_VALID_KINDS = {"sandbox", "offline"}


def _loads_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        data = json.loads(raw)
        return dict(data) if isinstance(data, dict) else {}
    return {}


def _map_domain_error(exc: Exception) -> AppError:
    if isinstance(exc, ExperimentStoreError):
        return AppError(503, "UNAVAILABLE", "实验存储暂不可用，请稍后重试")
    if isinstance(exc, ExperimentDomainError):
        return AppError(exc.status_code, exc.code, exc.message, exc.details)
    return AppError(503, "UNAVAILABLE", "实验服务暂不可用")


class ExperimentService:
    """API-081～085 业务服务（纯编排，通过仓储端口访问数据库）。"""

    def __init__(
        self,
        repository: PostgresExperimentRepository,
        settings: Settings,
        *,
        cancel_notifier: Callable[[list[int]], None] | None = None,
        embedder_model_id: str | None = None,
    ) -> None:
        self._repo = repository
        self._settings = settings
        self._cancel_notifier = cancel_notifier
        self._embedder_model_id = embedder_model_id or configured_embedding_model_id(self._settings)

    async def list_runs(
        self,
        *,
        actor_id: int,
        page: int,
        page_size: int,
        status: str | None,
        kind: str | None,
        created_by_raw: str | None,
    ) -> ExperimentListOut:
        if status is not None and status not in _VALID_STATUSES:
            raise AppError(422, "VALIDATION_ERROR", "status 枚举值非法")
        if kind is not None and kind not in _VALID_KINDS:
            raise AppError(422, "VALIDATION_ERROR", "kind 仅支持 sandbox 或 offline")
        created_by = parse_query_created_by(created_by_raw)
        try:
            bundle = await self._repo.list_experiments(
                actor_id=actor_id,
                status=status,
                kind=kind,
                created_by=created_by,
                page=page,
                page_size=page_size,
            )
        except (ExperimentStoreError, ExperimentDomainError) as exc:
            raise _map_domain_error(exc) from None

        cs = bundle.corpus_state
        cfg_no: int | None = None
        cfg_snap: dict[str, int | float | bool] | None = None
        if bundle.active_config is not None:
            cfg_no = bundle.active_config[0]
            cfg_snap = bundle.active_config[1]

        model_id = (self._settings.deepseek_model or "").strip() or None
        model_key = self._settings.deepseek_api_key.get_secret_value().strip()
        in_price = self._settings.experiment_llm_input_price_per_million
        out_price = self._settings.experiment_llm_output_price_per_million
        prices_configured = in_price is not None and out_price is not None

        runtime_defaults = ExperimentRuntimeDefaultsOut(
            model_id=model_id,
            model_configured=bool(model_id and model_key),
            max_tokens=int(self._settings.llm_max_tokens),
            input_token_budget_per_call=INPUT_TOKEN_BUDGET_PER_CALL,
            config_version_no=cfg_no,
            config_snapshot=cfg_snap,
            input_price_per_million_tokens=in_price,
            output_price_per_million_tokens=out_price,
            price_date=self._settings.experiment_llm_price_date,
            currency="CNY",
            prices_configured=prices_configured,
        )
        current_snapshot = CurrentSnapshotOut(
            snapshot_id=str(cs["snapshotId"]),
            as_of=cs["asOf"],
            document_count=int(cs["documentCount"]),
            chunk_count=int(cs["chunkCount"]),
            ready=bool(cs["ready"]),
        )
        return ExperimentListOut(
            items=[
                project_summary(row, frozen=_loads_dict(row.get("frozen_spec_text")))
                for row in bundle.rows
            ],
            page=page,
            page_size=page_size,
            total=bundle.total,
            current_snapshot=current_snapshot,
            runtime_defaults=runtime_defaults,
        )

    async def create_run(
        self,
        *,
        actor_id: int,
        body: ExperimentCreateRequest,
        idempotency_key: str,
        path: str,
        request_id: str,
    ) -> ExperimentAcceptedOut:
        parent_int = int(body.parent_run_id) if body.parent_run_id is not None else None
        request_hash = compute_create_request_hash(
            question=body.question,
            groups=body.groups,
            custom_arms=body.normalized_custom_arms(),
            as_of=body.as_of,
            snapshot_id=body.snapshot_id,
            parent_run_id=body.parent_run_id,
            rerun_groups=body.rerun_groups,
        )
        embedder_dim = EMBEDDING_DIMENSION
        try:
            try:
                result = await self._repo.create_experiment(
                    actor_id=actor_id,
                    idempotency_key=idempotency_key,
                    path=path,
                    request_hash=request_hash,
                    question=body.question,
                    groups=list(body.groups) if body.groups is not None else [],
                    custom_arms=body.normalized_custom_arms(),
                    as_of=body.as_of,
                    snapshot_id=body.snapshot_id,
                    parent_run_id=parent_int,
                    rerun_groups=body.rerun_groups,
                    settings=self._settings,
                    embedder_model_id=self._embedder_model_id,
                    embedder_dimension=embedder_dim,
                    topic_name_hint=classify_topic_name(body.question),
                    request_id=request_id,
                )
            except IdempotentReplaySignal as sig:
                result = await self._repo.get_accepted_by_id(run_id=sig.run_id, actor_id=actor_id)
        except (ExperimentStoreError, ExperimentDomainError) as exc:
            raise _map_domain_error(exc) from None
        return self._accepted_dto(result)

    @staticmethod
    def _accepted_dto(result: CreateResult) -> ExperimentAcceptedOut:
        return ExperimentAcceptedOut(
            run_id=str(result.run_id),
            status=result.status,
            kind="sandbox",
            mode=result.mode,
            custom_arms=(
                [
                    CustomArmOut.model_validate(
                        {
                            "armKey": arm["armKey"],
                            "label": arm["label"],
                            "scheme": arm["scheme"],
                            "enabled": arm.get("enabled", True),
                            "unavailableReason": arm.get("unavailableReason"),
                        }
                    )
                    for arm in result.custom_arms
                ]
                if result.custom_arms is not None
                else None
            ),
            groups=result.groups,
            target_groups=result.target_groups,
            estimated_calls=result.estimated_calls,
            config_version_no=result.config_version_no,
            snapshot_id=result.snapshot_id,
            parent_run_id=str(result.parent_run_id) if result.parent_run_id is not None else None,
            replayed=result.replayed,
            created_at=result.created_at,
        )

    async def get_detail(self, *, raw_run_id: str, actor_id: int) -> ExperimentDetailOut:
        run_id = parse_path_run_id(raw_run_id)
        try:
            bundle = await self._repo.get_detail_bundle(run_id=run_id, actor_id=actor_id)
        except (ExperimentStoreError, ExperimentDomainError) as exc:
            raise _map_domain_error(exc) from None

        run_row = bundle.run_row
        frozen = _loads_dict(run_row.get("frozen_spec_text"))
        group_masked = is_group_masked(run_row, frozen)
        summary = project_summary(run_row, frozen=frozen, item_rows=bundle.items_rows)
        blind_map = frozen.get("blindAliasMap")
        all_codes = [str(g) for g in run_row.get("groups") or []]
        frozen_out = project_frozen_spec(
            frozen,
            group_masked=group_masked,
            blind_alias_for_item=blind_map if isinstance(blind_map, Mapping) else {},
            all_group_codes=all_codes,
        )
        items_out = []
        for row in bundle.items_rows:
            iid = int(row["id"])
            verdicts = bundle.verdicts_by_item.get(iid, [])
            rating_count = len(verdicts)
            needs_arbitration = (
                len(verdicts) >= 2
                and verdicts[0] != verdicts[1]
                and row.get("final_verdict") is None
            )
            items_out.append(
                project_item(
                    row,
                    frozen=frozen,
                    group_masked=group_masked,
                    actor_id=actor_id,
                    visible_ratings=bundle.ratings_by_item.get(iid, []),
                    rating_count=rating_count,
                    needs_arbitration=needs_arbitration,
                )
            )
        drift_values = [
            it.stage_metrics.corpus_drifted
            for it in items_out
            if it.stage_metrics.corpus_drifted is not None
        ]
        corpus_drifted: bool | None = None
        if drift_values:
            corpus_drifted = any(v is True for v in drift_values)

        data = summary.model_dump()
        return ExperimentDetailOut(
            **data,
            frozen_spec=frozen_out,
            rerun_info=project_rerun_info(run_row, bundle.items_rows),
            corpus_drifted=corpus_drifted,
            items=items_out,
            notice=DETAIL_NOTICE,
            blind_notice=BLIND_NOTICE if group_masked else None,
        )

    async def cancel_run(
        self, *, raw_run_id: str, actor_id: int, request_id: str
    ) -> ExperimentCancelOut:
        run_id = parse_path_run_id(raw_run_id)
        try:
            res = await self._repo.cancel_experiment(
                run_id=run_id, actor_id=actor_id, request_id=request_id
            )
        except (ExperimentStoreError, ExperimentDomainError) as exc:
            raise _map_domain_error(exc) from None
        if res.changed and res.cancelled_item_ids and self._cancel_notifier is not None:
            self._cancel_notifier(res.cancelled_item_ids)
        return ExperimentCancelOut(
            run_id=str(res.run_id),
            status=res.status,
            previous_status=res.previous_status,
            cancelled_count=res.cancelled_count,
            total_cancelled_count=res.total_cancelled_count,
            succeeded_count=res.succeeded_count,
            failed_count=res.failed_count,
            changed=res.changed,
            revision=res.revision,
            finished_at=res.finished_at,
            updated_at=res.updated_at,
        )

    async def create_rating(
        self,
        *,
        raw_run_id: str,
        body: RatingCreateRequest,
        if_match: int | None,
        actor_id: int,
        request_id: str,
    ) -> tuple[RatingOut, bool]:
        run_id = parse_path_run_id(raw_run_id)
        item_id = int(body.item_id)
        scores_dict = body.normalized_scores()
        try:
            row, is_new = await self._repo.create_rating(
                run_id=run_id,
                item_id=item_id,
                actor_id=actor_id,
                verdict=body.verdict,
                reason=body.reason,
                scores_dict=scores_dict,
                if_match=if_match,
                request_id=request_id,
            )
        except (ExperimentStoreError, ExperimentDomainError) as exc:
            raise _map_domain_error(exc) from None
        return project_rating(row), is_new
