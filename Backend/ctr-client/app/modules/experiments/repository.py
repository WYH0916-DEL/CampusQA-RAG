"""FR-A13 实验仓储：SQLAlchemy text() 参数绑定 SQL、咨询锁、同事务幂等与审计。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import asyncpg
from campusqa_shared.rag.config import RagConfig
from sqlalchemy import BigInteger, Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.experiments.constants import (
    BEIJING,
    GROUP_ORDER,
    TERMINAL_RUN_STATUSES,
    prepare_custom_arms,
)
from app.modules.experiments.errors import (
    CorpusNotReadyError,
    DailyBudgetExceededError,
    ExperimentConfigUnavailableError,
    ExperimentDomainError,
    ExperimentNotFoundError,
    ExperimentStoreError,
    IdempotencyConflictError,
    IdempotentReplaySignal,
    InProgressConflictError,
    InvalidItemStateError,
    RatingRevisionConflictError,
    SnapshotStaleError,
    UnlockPreconditionError,
)
from app.modules.experiments.freeze import (
    beijing_day_bounds_utc,
    build_frozen_spec,
    corpus_state_from_rows,
    resolve_topic_id,
)
from app.modules.experiments.state_machine import resolve_run_status

_STORE_CAUGHT = (
    SQLAlchemyError,
    asyncpg.PostgresError,
    asyncpg.InterfaceError,
    OSError,
    TimeoutError,
)
_PASSTHROUGH = (ExperimentDomainError, IdempotentReplaySignal)


@asynccontextmanager
async def _session_tx(
    session: AsyncSession, *, rr: bool = False, ro: bool = False
) -> AsyncIterator[AsyncSession]:
    try:
        async with session.begin():
            if rr and ro:
                iso_sql = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
            elif rr:
                iso_sql = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
            else:
                iso_sql = "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
            await session.execute(text(iso_sql))
            await session.execute(text("SET LOCAL statement_timeout = '5s'"))
            await session.execute(text("SET LOCAL lock_timeout = '3s'"))
            yield session
    except _PASSTHROUGH:
        raise
    except _STORE_CAUGHT as exc:
        raise ExperimentStoreError("experiment store failure") from exc


@asynccontextmanager
async def _factory_tx(
    factory: async_sessionmaker[AsyncSession], *, rr: bool = False, ro: bool = False
) -> AsyncIterator[AsyncSession]:
    try:
        async with factory() as session:
            async with _session_tx(session, rr=rr, ro=ro) as bound:
                yield bound
    except _PASSTHROUGH:
        raise
    except _STORE_CAUGHT as exc:
        raise ExperimentStoreError("experiment store failure") from exc


SET_RR_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"
SET_RC_SQL = "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"

RUN_ADVISORY_LOCK_SQL = """
    SELECT pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtext('campusqa.experiment.run'),
        pg_catalog.hashtext(CAST(:run_id_text AS text))
    )
"""

DAILY_BUDGET_LOCK_SQL = """
    SELECT pg_catalog.pg_advisory_xact_lock(
        pg_catalog.hashtext('campusqa.experiment.daily_budget'),
        pg_catalog.hashtext(CAST(:bj_date_text AS text))
    )
"""

CLAIM_GLOBAL_LOCK_SQL = (
    "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('campusqa.experiment.claim'), 0)"
)

LIST_WHERE_BASE = "(r.kind = 'offline' OR r.created_by = CAST(:actor_id AS bigint))"

LIST_COUNT_SQL = """
    SELECT count(*)
    FROM public.experiment_runs AS r
    WHERE {where_clause}
"""

LIST_ITEMS_SQL = """
    SELECT
        r.id, r.kind, r.status, r.question, r.groups, r.as_of,
        CAST(r.frozen_spec AS text) AS frozen_spec_text,
        r.parent_run_id, r.estimated_calls, r.unlocked_at, r.created_by,
        r.revision, r.started_at, r.finished_at, r.created_at, r.updated_at,
        COALESCE(u.nickname, CAST(r.created_by AS text)) AS created_by_name,
        COALESCE(agg.item_count, 0) AS item_count,
        COALESCE(agg.succeeded_count, 0) AS succeeded_count,
        COALESCE(agg.failed_count, 0) AS failed_count,
        COALESCE(agg.cancelled_count, 0) AS cancelled_count
    FROM public.experiment_runs AS r
    LEFT JOIN public.users AS u ON u.id = r.created_by
    LEFT JOIN (
        SELECT
            i.run_id,
            COUNT(*) AS item_count,
            COUNT(*) FILTER (WHERE i.status = 'succeeded') AS succeeded_count,
            COUNT(*) FILTER (WHERE i.status = 'failed') AS failed_count,
            COUNT(*) FILTER (WHERE i.status = 'cancelled') AS cancelled_count
        FROM public.experiment_items AS i
        GROUP BY i.run_id
    ) AS agg ON agg.run_id = r.id
    WHERE {where_clause}
    ORDER BY r.created_at DESC, r.id DESC
    LIMIT CAST(:limit AS integer) OFFSET CAST(:offset AS integer)
"""

CORPUS_SNAPSHOT_SQL = """
    SELECT
        d.id AS document_id,
        v.version_no,
        COALESCE(v.file_hash, '') AS file_hash,
        v.chunk_count,
        COALESCE(cm.embedding_models, ARRAY[]::text[]) AS embedding_models
    FROM public.documents AS d
    JOIN public.document_versions AS v
      ON v.document_id = d.id AND v.version_no = d.current_version
    LEFT JOIN (
        SELECT document_id, version_no,
               array_agg(embedding_model ORDER BY embedding_model) AS embedding_models
        FROM (
            SELECT DISTINCT c.document_id, c.version_no, c.embedding_model
            FROM public.chunks AS c
            WHERE c.is_deleted = false AND c.embedding IS NOT NULL
        ) AS distinct_models
        GROUP BY document_id, version_no
    ) AS cm
      ON cm.document_id = d.id AND cm.version_no = v.version_no
    WHERE d.publish_status = 'published'
      AND v.status = 'ready'
      AND d.is_deleted = false
      AND v.chunk_count > 0
    ORDER BY d.id ASC
"""

ACTIVE_CONFIG_SQL = """
    SELECT version_no, CAST(config_snapshot AS text) AS config_snapshot
    FROM public.rag_config_versions
    WHERE is_active = true
    LIMIT 1
"""

TOPICS_ENABLED_SQL = "SELECT id, name FROM public.topics WHERE enabled = true"

OP_RESERVE_SQL = """
    INSERT INTO public.operation_keys AS existing
        (actor_id, method, path, request_key, request_hash, status, expires_at)
    VALUES (
        CAST(:actor_id AS bigint), 'POST', CAST(:path AS text), CAST(:request_key AS varchar),
        CAST(:request_hash AS char(64)), 'processing', statement_timestamp() + interval '24 hours'
    )
    ON CONFLICT (actor_id, method, path, request_key) DO UPDATE SET
        request_hash = EXCLUDED.request_hash,
        status = 'processing',
        result_ref = NULL,
        expires_at = CASE
            WHEN existing.expires_at <= statement_timestamp()
                THEN statement_timestamp() + interval '24 hours'
            ELSE existing.expires_at
        END
    WHERE existing.expires_at <= statement_timestamp()
       OR (existing.status = 'failed' AND existing.request_hash = EXCLUDED.request_hash)
    RETURNING id, updated_at, CAST(xmin AS text) AS row_version
"""

OP_READ_EXISTING_SQL = """
    SELECT id, status, request_hash, result_ref
    FROM public.operation_keys
    WHERE actor_id = CAST(:actor_id AS bigint)
      AND method = 'POST'
      AND path = CAST(:path AS text)
      AND request_key = CAST(:request_key AS varchar)
    FOR UPDATE
"""

OP_MARK_DONE_SQL = """
    UPDATE public.operation_keys
    SET status = 'done', result_ref = CAST(:run_id_text AS text)
    WHERE id = CAST(:op_id AS bigint)
      AND status = 'processing'
      AND updated_at = CAST(:updated_at AS timestamptz)
      AND CAST(xmin AS text) = CAST(:row_version AS text)
    RETURNING id
"""

DAILY_USED_LLM_SQL = """
    SELECT COALESCE(SUM(sub.cnt), 0)
    FROM (
        SELECT i.run_id, COUNT(*) AS cnt
        FROM public.experiment_items AS i
        GROUP BY i.run_id
    ) AS sub
    JOIN public.experiment_runs AS r ON r.id = sub.run_id
    WHERE r.kind = 'sandbox'
      AND r.created_at >= CAST(:day_start_utc AS timestamptz)
      AND r.created_at < CAST(:day_end_utc AS timestamptz)
"""

PARENT_RUN_SQL = """
    SELECT id, kind, status, question, groups, as_of,
           CAST(frozen_spec AS text) AS frozen_spec_text, created_by
    FROM public.experiment_runs
    WHERE id = CAST(:parent_id AS bigint)
"""

PARENT_FAILED_GROUPS_SQL = """
    SELECT group_code
    FROM public.experiment_items
    WHERE run_id = CAST(:run_id AS bigint) AND status IN ('failed', 'cancelled')
    ORDER BY group_code ASC
"""

INSERT_RUN_SQL = """
    INSERT INTO public.experiment_runs (
        kind, status, question, groups, as_of, frozen_spec,
        parent_run_id, estimated_calls, created_by, revision
    ) VALUES (
        CAST(:kind AS text), 'queued', CAST(:question AS varchar), CAST(:groups AS text[]),
        CAST(:as_of AS date), CAST(:frozen_spec AS jsonb),
        CAST(:parent_run_id AS bigint), CAST(:estimated_calls AS integer),
        CAST(:created_by AS bigint), 1
    )
    RETURNING id, created_at, updated_at
"""

INSERT_ITEM_SQL = """
    INSERT INTO public.experiment_items (run_id, group_code, status)
    VALUES (CAST(:run_id AS bigint), CAST(:group_code AS text), 'queued')
    RETURNING id
"""

INSERT_AUDIT_SQL = """
    INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail)
    VALUES (
        CAST(:actor_id AS bigint), CAST(:action AS varchar), CAST(:target_type AS varchar),
        CAST(:target_id AS bigint), CAST(:detail AS jsonb)
    )
"""

DETAIL_RUN_SQL = """
    SELECT
        r.id, r.kind, r.status, r.question, r.groups, r.as_of,
        CAST(r.frozen_spec AS text) AS frozen_spec_text,
        r.parent_run_id, r.estimated_calls, r.unlocked_at, r.created_by,
        r.revision, r.started_at, r.finished_at, r.created_at, r.updated_at,
        COALESCE(u.nickname, CAST(r.created_by AS text)) AS created_by_name
    FROM public.experiment_runs AS r
    LEFT JOIN public.users AS u ON u.id = r.created_by
    WHERE r.id = CAST(:run_id AS bigint)
      AND (r.kind = 'offline' OR r.created_by = CAST(:actor_id AS bigint))
"""

DETAIL_ITEMS_SQL = """
    SELECT
        id, run_id, group_code, status, outcome, visible_answer,
        CAST(citations_snapshot AS text) AS citations_snapshot,
        CAST(stage_metrics AS text) AS stage_metrics,
        error_code, final_verdict, revision,
        started_at, finished_at, created_at, updated_at
    FROM public.experiment_items
    WHERE run_id = CAST(:run_id AS bigint)
    ORDER BY id ASC
"""

DETAIL_VISIBLE_RATINGS_SQL = """
    SELECT
        id, item_id, reviewer_id, verdict, reason,
        CAST(scores AS text) AS scores_text,
        revision, created_at, updated_at
    FROM public.experiment_ratings
    WHERE item_id IN (
        SELECT id FROM public.experiment_items WHERE run_id = CAST(:run_id AS bigint)
    )
      AND (CAST(:group_masked AS boolean) = false OR reviewer_id = CAST(:actor_id AS bigint))
    ORDER BY item_id ASC, created_at ASC, id ASC
"""

DETAIL_REVIEWER_ORDER_SQL = """
    SELECT item_id, reviewer_id, id AS first_id, verdict
    FROM public.experiment_ratings
    WHERE item_id IN (
        SELECT id FROM public.experiment_items WHERE run_id = CAST(:run_id AS bigint)
    )
    ORDER BY item_id ASC, id ASC
"""

CLAIM_CANDIDATES_SQL = """
    SELECT i.id AS item_id, i.run_id
    FROM public.experiment_items AS i
    JOIN public.experiment_runs AS r ON r.id = i.run_id
    WHERE i.status = 'queued'
      AND r.status IN ('queued', 'running')
    ORDER BY i.created_at ASC, i.id ASC
    LIMIT CAST(:limit AS integer)
"""

LOCK_PARENT_RUNS_FOR_CLAIM_SQL = """
    SELECT id, status
    FROM public.experiment_runs
    WHERE id = ANY(CAST(:run_ids AS bigint[]))
      AND status IN ('queued', 'running')
    ORDER BY id ASC
    FOR UPDATE
"""

CLAIM_ONE_ITEM_SQL = """
    UPDATE public.experiment_items
    SET status = 'running',
        lease_owner = CAST(:lease_owner AS uuid),
        lease_until = statement_timestamp()
            + make_interval(secs => CAST(:lease_secs AS double precision)),
        attempt_count = attempt_count + 1,
        started_at = COALESCE(started_at, statement_timestamp()),
        revision = revision + 1
    WHERE id = CAST(:item_id AS bigint)
      AND run_id = CAST(:run_id AS bigint)
      AND status = 'queued'
    RETURNING id, run_id, group_code, lease_owner, lease_until, attempt_count
"""

RUN_QUEUED_TO_RUNNING_SQL = """
    UPDATE public.experiment_runs
    SET status = 'running',
        started_at = COALESCE(started_at, statement_timestamp()),
        revision = revision + 1
    WHERE id = CAST(:run_id AS bigint)
      AND status = 'queued'
    RETURNING id
"""

HEARTBEAT_RENEW_SQL = """
    UPDATE public.experiment_items
    SET lease_until = statement_timestamp()
        + make_interval(secs => CAST(:lease_secs AS double precision))
    WHERE id = CAST(:item_id AS bigint)
      AND status = 'running'
      AND lease_owner = CAST(:lease_owner AS uuid)
    RETURNING id
"""

ITEM_EXEC_CONTEXT_SQL = """
    SELECT i.id AS item_id, i.run_id, i.group_code, i.status AS item_status,
           r.question AS question,
           CAST(i.lease_owner AS text) AS lease_owner_text,
           CAST(r.frozen_spec AS text) AS frozen_spec_text
    FROM public.experiment_items AS i
    JOIN public.experiment_runs AS r ON r.id = i.run_id
    WHERE i.id = CAST(:item_id AS bigint)
"""

REAP_CANDIDATE_IDS_SQL = """
    SELECT i.id AS item_id, i.run_id
    FROM public.experiment_items AS i
    WHERE i.status = 'running'
      AND i.lease_until < statement_timestamp()
    ORDER BY i.run_id ASC, i.id ASC
    LIMIT CAST(:limit AS integer)
"""

REAP_ONE_CAS_SQL = """
    UPDATE public.experiment_items
    SET status = 'failed',
        outcome = NULL,
        error_code = 'UNAVAILABLE',
        finished_at = statement_timestamp(),
        lease_owner = NULL,
        lease_until = NULL,
        stage_metrics = stage_metrics || CAST(:metrics_patch AS jsonb),
        revision = revision + 1
    WHERE id = CAST(:item_id AS bigint)
      AND status = 'running'
      AND lease_until < statement_timestamp()
    RETURNING id, run_id, revision
"""

FINALIZE_ITEM_SUCCESS_SQL = """
    UPDATE public.experiment_items
    SET status = 'succeeded',
        outcome = CAST(:outcome AS text),
        visible_answer = :visible_answer,
        citations_snapshot = CAST(:citations_snapshot AS jsonb),
        stage_metrics = CAST(:stage_metrics AS jsonb),
        error_code = NULL,
        finished_at = statement_timestamp(),
        lease_owner = NULL,
        lease_until = NULL,
        revision = revision + 1
    WHERE id = CAST(:item_id AS bigint)
      AND status = 'running'
      AND lease_owner = CAST(:lease_owner AS uuid)
    RETURNING id, run_id, revision
"""

FINALIZE_ITEM_FAILED_SQL = """
    UPDATE public.experiment_items
    SET status = 'failed',
        outcome = NULL,
        visible_answer = :visible_answer,
        citations_snapshot = CAST(:citations_snapshot AS jsonb),
        stage_metrics = CAST(:stage_metrics AS jsonb),
        error_code = CAST(:error_code AS text),
        finished_at = statement_timestamp(),
        lease_owner = NULL,
        lease_until = NULL,
        revision = revision + 1
    WHERE id = CAST(:item_id AS bigint)
      AND status = 'running'
      AND lease_owner = CAST(:lease_owner AS uuid)
    RETURNING id, run_id, revision
"""

RUN_ITEM_COUNTS_SQL = """
    SELECT
        COUNT(*) AS item_count,
        COUNT(*) FILTER (WHERE status = 'succeeded') AS succeeded,
        COUNT(*) FILTER (WHERE status = 'failed') AS failed,
        COUNT(*) FILTER (WHERE status = 'cancelled') AS cancelled,
        COUNT(*) FILTER (WHERE status IN ('queued', 'running')) AS non_terminal
    FROM public.experiment_items
    WHERE run_id = CAST(:run_id AS bigint)
"""

RUN_STATUS_READ_SQL = "SELECT status FROM public.experiment_runs WHERE id = CAST(:run_id AS bigint)"

RUN_UPDATE_AGGREGATE_SQL = """
    UPDATE public.experiment_runs
    SET status = CAST(:new_status AS text),
        started_at = CASE
            WHEN CAST(:new_status AS text) = 'running'
            THEN COALESCE(started_at, statement_timestamp())
            ELSE started_at
        END,
        finished_at = CASE
            WHEN CAST(:new_status AS text) IN ('succeeded', 'partial_failed', 'failed', 'cancelled')
            THEN COALESCE(finished_at, statement_timestamp())
            ELSE NULL
        END,
        revision = revision + 1
    WHERE id = CAST(:run_id AS bigint)
    RETURNING id, status AS new_status, revision, finished_at, updated_at
"""

CANCEL_LOCK_RUN_SQL = """
    SELECT id, kind, status, created_by, revision, finished_at, updated_at
    FROM public.experiment_runs
    WHERE id = CAST(:run_id AS bigint)
    FOR UPDATE
"""

CANCEL_ITEMS_SQL = """
    UPDATE public.experiment_items
    SET status = 'cancelled',
        outcome = NULL,
        error_code = NULL,
        finished_at = statement_timestamp(),
        lease_owner = NULL,
        lease_until = NULL,
        revision = revision + 1
    WHERE run_id = CAST(:run_id AS bigint)
      AND status IN ('queued', 'running')
    RETURNING id
"""

RATING_LOCK_RUN_SQL = """
    SELECT id, kind, status, created_by
    FROM public.experiment_runs
    WHERE id = CAST(:run_id AS bigint)
      AND (kind = 'offline' OR created_by = CAST(:actor_id AS bigint))
    FOR UPDATE
"""

RATING_LOCK_ITEM_SQL = """
    SELECT id, run_id, status, final_verdict, revision
    FROM public.experiment_items
    WHERE id = CAST(:item_id AS bigint)
    FOR UPDATE
"""

RATING_FIND_MINE_SQL = """
    SELECT id, item_id, reviewer_id, verdict, reason,
           CAST(scores AS text) AS scores_text, revision, created_at, updated_at
    FROM public.experiment_ratings
    WHERE item_id = CAST(:item_id AS bigint)
      AND reviewer_id = CAST(:actor_id AS bigint)
"""

RATING_INSERT_SQL = """
    INSERT INTO public.experiment_ratings (
        item_id, reviewer_id, verdict, reason, scores, revision
    ) VALUES (
        CAST(:item_id AS bigint), CAST(:reviewer_id AS bigint),
        CAST(:verdict AS text), :reason, CAST(:scores AS jsonb), 1
    )
    RETURNING id, item_id, reviewer_id, verdict, reason,
              CAST(scores AS text) AS scores_text, revision, created_at, updated_at
"""

RATING_UPDATE_CAS_SQL = """
    UPDATE public.experiment_ratings
    SET verdict = CAST(:verdict AS text),
        reason = :reason,
        scores = CAST(:scores AS jsonb),
        revision = revision + 1
    WHERE id = CAST(:rating_id AS bigint)
      AND item_id = CAST(:item_id AS bigint)
      AND reviewer_id = CAST(:actor_id AS bigint)
      AND revision = CAST(:expected_revision AS integer)
    RETURNING id, item_id, reviewer_id, verdict, reason,
              CAST(scores AS text) AS scores_text, revision, created_at, updated_at
"""

RATING_REVIEWERS_ORDER_SQL = """
    SELECT reviewer_id, MIN(id) AS first_id
    FROM public.experiment_ratings
    WHERE item_id = CAST(:item_id AS bigint)
    GROUP BY reviewer_id
    ORDER BY first_id ASC
"""

ITEM_WRITE_FINAL_VERDICT_SQL = """
    UPDATE public.experiment_items
    SET final_verdict = CAST(:verdict AS text),
        revision = revision + 1
    WHERE id = CAST(:item_id AS bigint)
      AND status = 'succeeded'
      AND final_verdict IS NULL
    RETURNING id
"""

UNLOCK_INTERNAL_PRECHECK_SQL = """
    SELECT r.id, r.kind, r.status, r.unlocked_at, r.revision,
           CAST(r.frozen_spec AS text) AS frozen_spec_text
    FROM public.experiment_runs AS r
    WHERE r.id = CAST(:run_id AS bigint)
    FOR UPDATE
"""

UNLOCK_SUCCEEDED_ITEMS_SQL = """
    SELECT id, final_verdict
    FROM public.experiment_items
    WHERE run_id = CAST(:run_id AS bigint) AND status = 'succeeded'
    ORDER BY id ASC
"""

UNLOCK_TOP2_VERDICTS_SQL = """
    SELECT verdict
    FROM public.experiment_ratings
    WHERE item_id = CAST(:item_id AS bigint)
    ORDER BY id ASC
    LIMIT 2
"""

UNLOCK_INTERNAL_UPDATE_SQL = """
    UPDATE public.experiment_runs
    SET unlocked_at = statement_timestamp(),
        revision = revision + 1
    WHERE id = CAST(:run_id AS bigint)
      AND kind = 'offline'
      AND unlocked_at IS NULL
    RETURNING id, unlocked_at, revision
"""


def _domain_422(field: str, message: str) -> ExperimentDomainError:
    return ExperimentDomainError(
        422, "VALIDATION_ERROR", message, [{"field": field, "message": message}]
    )


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        data = json.loads(raw)
        return dict(data) if isinstance(data, dict) else {}
    return {}


def _norm_scores(raw: Any) -> dict[str, Any] | None:
    data = _parse_json_dict(raw) if raw is not None else {}
    return data or None


def _insert_audit_stmt():
    return text(INSERT_AUDIT_SQL)


async def _write_audit(
    session: AsyncSession,
    *,
    actor_id: int | None,
    action: str,
    target_type: str,
    target_id: int,
    detail: Mapping[str, Any],
) -> None:
    payload = json.dumps(dict(detail), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    await session.execute(
        _insert_audit_stmt(),
        {
            "actor_id": actor_id,
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "detail": payload,
        },
    )


async def _run_advisory_lock(session: AsyncSession, run_id: int) -> None:
    await session.execute(text(RUN_ADVISORY_LOCK_SQL), {"run_id_text": str(run_id)})


async def _recompute_run_in_tx(
    session: AsyncSession,
    *,
    run_id: int,
    cancel_requested: bool,
    request_id: str,
    actor_id: int | None,
    write_finish_audit: bool,
) -> None:
    current_status = str(await session.scalar(text(RUN_STATUS_READ_SQL), {"run_id": run_id}))
    counts_row = (
        (await session.execute(text(RUN_ITEM_COUNTS_SQL), {"run_id": run_id})).mappings().one()
    )
    new_status = resolve_run_status(
        old_status=current_status,  # type: ignore[arg-type]
        item_count=int(counts_row["item_count"]),
        succeeded=int(counts_row["succeeded"]),
        failed=int(counts_row["failed"]),
        cancelled=int(counts_row["cancelled"]),
        non_terminal=int(counts_row["non_terminal"]),
        cancel_requested=cancel_requested,
    )
    if new_status == current_status:
        return
    if current_status == "queued" and new_status not in ("running", "cancelled"):
        await session.execute(text(RUN_QUEUED_TO_RUNNING_SQL), {"run_id": run_id})
    upd = (
        (
            await session.execute(
                text(RUN_UPDATE_AGGREGATE_SQL), {"new_status": new_status, "run_id": run_id}
            )
        )
        .mappings()
        .one()
    )
    if (
        write_finish_audit
        and current_status not in TERMINAL_RUN_STATUSES
        and new_status in TERMINAL_RUN_STATUSES
    ):
        await _write_audit(
            session,
            actor_id=actor_id,
            action="experiment.finish",
            target_type="experiment_run",
            target_id=run_id,
            detail={
                "requestId": request_id,
                "status": new_status,
                "succeededCount": int(counts_row["succeeded"]),
                "failedCount": int(counts_row["failed"]),
                "cancelledCount": int(counts_row["cancelled"]),
                "revision": int(upd["revision"]),
            },
        )


@dataclass(frozen=True, slots=True)
class ListBundle:
    rows: list[Mapping[str, Any]]
    total: int
    corpus_state: dict[str, Any]
    active_config: tuple[int, dict[str, Any]] | None


@dataclass(frozen=True, slots=True)
class DetailBundle:
    run_row: Mapping[str, Any]
    items_rows: list[Mapping[str, Any]]
    ratings_by_item: dict[int, list[Mapping[str, Any]]]
    verdicts_by_item: dict[int, list[str]]


@dataclass(frozen=True, slots=True)
class CreateResult:
    run_id: int
    status: str
    kind: str
    groups: list[str]
    target_groups: list[str]
    estimated_calls: int
    config_version_no: int
    snapshot_id: str
    parent_run_id: int | None
    replayed: bool
    created_at: datetime
    mode: str = "legacy"
    custom_arms: list[dict[str, Any]] | None = None


@dataclass(frozen=True, slots=True)
class CancelResult:
    run_id: int
    status: str
    previous_status: str
    cancelled_count: int
    total_cancelled_count: int
    succeeded_count: int
    failed_count: int
    changed: bool
    revision: int
    finished_at: datetime | None
    updated_at: datetime
    cancelled_item_ids: list[int]


class PostgresExperimentRepository:
    """HTTP 请求级实验仓储（复用注入的 AsyncSession，内部自管短事务）。"""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_experiments(
        self,
        *,
        actor_id: int,
        status: str | None,
        kind: str | None,
        created_by: int | None,
        page: int,
        page_size: int,
    ) -> ListBundle:
        where_parts = [LIST_WHERE_BASE]
        params: dict[str, Any] = {"actor_id": actor_id}
        if status is not None:
            where_parts.append("r.status = CAST(:status AS text)")
            params["status"] = status
        if kind is not None:
            where_parts.append("r.kind = CAST(:kind AS text)")
            params["kind"] = kind
        if created_by is not None:
            where_parts.append("r.created_by = CAST(:created_by AS bigint)")
            params["created_by"] = created_by
        where_clause = " AND ".join(where_parts)

        async with _session_tx(self._session, rr=True, ro=True) as s:
            total = int(
                await s.scalar(text(LIST_COUNT_SQL.format(where_clause=where_clause)), params)
            )
            list_params = {**params, "limit": page_size, "offset": (page - 1) * page_size}
            items = (
                (
                    await s.execute(
                        text(LIST_ITEMS_SQL.format(where_clause=where_clause)), list_params
                    )
                )
                .mappings()
                .all()
            )
            corpus_rows = (await s.execute(text(CORPUS_SNAPSHOT_SQL))).mappings().all()
            cfg_row = (await s.execute(text(ACTIVE_CONFIG_SQL))).mappings().one_or_none()

        corpus_state = corpus_state_from_rows(corpus_rows)
        active_cfg: tuple[int, dict[str, Any]] | None = None
        if cfg_row is not None:
            parsed_cfg = RagConfig.model_validate(json.loads(str(cfg_row["config_snapshot"])))
            active_cfg = (int(cfg_row["version_no"]), parsed_cfg.model_dump(by_alias=True))
        return ListBundle(
            rows=[dict(r) for r in items],
            total=total,
            corpus_state=corpus_state,
            active_config=active_cfg,
        )

    async def get_detail_bundle(self, *, run_id: int, actor_id: int) -> DetailBundle:
        async with _session_tx(self._session, rr=True, ro=True) as s:
            run_row = (
                (await s.execute(text(DETAIL_RUN_SQL), {"run_id": run_id, "actor_id": actor_id}))
                .mappings()
                .one_or_none()
            )
            if run_row is None:
                raise ExperimentNotFoundError()
            frozen = _parse_json_dict(run_row["frozen_spec_text"])
            group_masked = bool(frozen.get("blind") is True and run_row["unlocked_at"] is None)
            items_raw = (
                (await s.execute(text(DETAIL_ITEMS_SQL), {"run_id": run_id})).mappings().all()
            )
            if group_masked:
                items_sorted = sorted(items_raw, key=lambda r: int(r["id"]))
            else:
                items_sorted = sorted(items_raw, key=lambda r: (str(r["group_code"]), int(r["id"])))
            ratings_raw = (
                (
                    await s.execute(
                        text(DETAIL_VISIBLE_RATINGS_SQL),
                        {"run_id": run_id, "group_masked": group_masked, "actor_id": actor_id},
                    )
                )
                .mappings()
                .all()
            )
            order_raw = (
                (await s.execute(text(DETAIL_REVIEWER_ORDER_SQL), {"run_id": run_id}))
                .mappings()
                .all()
            )

        ratings_by_item: dict[int, list[Mapping[str, Any]]] = {}
        for r in ratings_raw:
            ratings_by_item.setdefault(int(r["item_id"]), []).append(dict(r))
        order_by_item: dict[int, list[str]] = {}
        for row in order_raw:
            order_by_item.setdefault(int(row["item_id"]), []).append(str(row["verdict"]))
        return DetailBundle(
            run_row=dict(run_row),
            items_rows=[dict(r) for r in items_sorted],
            ratings_by_item=ratings_by_item,
            verdicts_by_item=order_by_item,
        )

    async def get_accepted_by_id(self, *, run_id: int, actor_id: int) -> CreateResult:
        async with _session_tx(self._session, rr=True, ro=True) as s:
            run_row = (
                (await s.execute(text(DETAIL_RUN_SQL), {"run_id": run_id, "actor_id": actor_id}))
                .mappings()
                .one_or_none()
            )
            if run_row is None:
                raise ExperimentStoreError("idempotent replay target not visible")
            items = (await s.execute(text(DETAIL_ITEMS_SQL), {"run_id": run_id})).mappings().all()
        frozen = _parse_json_dict(run_row["frozen_spec_text"])
        groups = sorted(str(g) for g in run_row["groups"])
        raw_target_groups = sorted({str(r["group_code"]) for r in items})
        if frozen.get("mode") == "custom":
            target_groups = raw_target_groups
            groups = []
            custom_arms = frozen.get("customArms")
            mode = "custom"
        else:
            target_groups = raw_target_groups
            custom_arms = None
            mode = "legacy"
        return CreateResult(
            run_id=int(run_row["id"]),
            status=str(run_row["status"]),
            kind="sandbox",
            groups=groups,
            target_groups=target_groups,
            estimated_calls=int(run_row["estimated_calls"]),
            config_version_no=int(frozen.get("configVersionNo", 1)),
            snapshot_id=str(frozen.get("corpus", {}).get("snapshotId", "")),
            parent_run_id=int(run_row["parent_run_id"])
            if run_row["parent_run_id"] is not None
            else None,
            replayed=True,
            created_at=run_row["created_at"],
            mode=mode,
            custom_arms=custom_arms if isinstance(custom_arms, list) else None,
        )

    async def create_experiment(
        self,
        *,
        actor_id: int,
        idempotency_key: str,
        path: str,
        request_hash: str,
        question: str,
        groups: list[str],
        as_of: date,
        snapshot_id: str,
        parent_run_id: int | None,
        rerun_groups: list[str] | None,
        settings: Any,
        embedder_model_id: str,
        embedder_dimension: int,
        topic_name_hint: str,
        request_id: str,
        custom_arms: list[dict[str, Any]] | None = None,
    ) -> CreateResult:
        bj_today = datetime.now(BEIJING).date()
        day_start_utc, day_end_utc = beijing_day_bounds_utc(bj_today)
        prepared_custom: list[dict[str, Any]] | None = None
        if custom_arms is not None:
            try:
                prepared_custom = prepare_custom_arms(custom_arms)
            except ValueError as exc:
                raise _domain_422("customArms", str(exc)) from None

        # 创建写事务采用 READ COMMITTED：与项目已验证 operation_keys UPSERT 行锁协议一致，
        # 冲突提交后立即可读到最新 done 行；语料快照由单条 SQL 获取语句级一致性快照。
        async with _session_tx(self._session, rr=False) as s:
            await s.execute(text(DAILY_BUDGET_LOCK_SQL), {"bj_date_text": bj_today.isoformat()})
            reserved = (
                (
                    await s.execute(
                        text(OP_RESERVE_SQL),
                        {
                            "actor_id": actor_id,
                            "path": path,
                            "request_key": idempotency_key,
                            "request_hash": request_hash,
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
            if reserved is None:
                existing = (
                    (
                        await s.execute(
                            text(OP_READ_EXISTING_SQL),
                            {"actor_id": actor_id, "path": path, "request_key": idempotency_key},
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if existing is None:
                    raise ExperimentStoreError("operation key missing after conflict")
                if str(existing["request_hash"]) != request_hash:
                    raise IdempotencyConflictError()
                if existing["status"] == "done" and existing["result_ref"] is not None:
                    raise IdempotentReplaySignal(int(str(existing["result_ref"])))
                raise InProgressConflictError()

            cfg_row = (await s.execute(text(ACTIVE_CONFIG_SQL))).mappings().one_or_none()
            if cfg_row is None:
                raise ExperimentConfigUnavailableError()
            config = RagConfig.model_validate(json.loads(str(cfg_row["config_snapshot"])))
            config_version_no = int(cfg_row["version_no"])

            corpus_state: dict[str, Any] | None = None
            parent_frozen: Mapping[str, Any] | None = None
            corpus_block: dict[str, Any] | None = None
            topic_id: int | None = None
            effective_as_of = as_of
            storage_groups: list[str] = []
            target_storage_groups: list[str] = []

            if parent_run_id is None:
                corpus_rows = (await s.execute(text(CORPUS_SNAPSHOT_SQL))).mappings().all()
                corpus_state = corpus_state_from_rows(corpus_rows)
                if not corpus_state["ready"]:
                    raise CorpusNotReadyError()
                if snapshot_id != str(corpus_state["snapshotId"]):
                    raise SnapshotStaleError(str(corpus_state["snapshotId"]))
                from app.modules.experiments.freeze import build_corpus_frozen_block

                corpus_block = build_corpus_frozen_block(
                    corpus_state,
                    embedder_model_id=embedder_model_id,
                    embedder_dimension=embedder_dimension,
                )
                if prepared_custom is not None:
                    storage_groups = [str(arm["armKey"]) for arm in prepared_custom]
                    target_storage_groups = list(storage_groups)
                else:
                    storage_groups = list(groups)
                    target_storage_groups = list(groups)
                topic_rows = (await s.execute(text(TOPICS_ENABLED_SQL))).mappings().all()
                topic_id = resolve_topic_id(
                    topic_rows, question=question, topic_name_hint=topic_name_hint
                )
            else:
                parent = (
                    (await s.execute(text(PARENT_RUN_SQL), {"parent_id": parent_run_id}))
                    .mappings()
                    .one_or_none()
                )
                if parent is None or (
                    parent["kind"] == "sandbox" and int(parent["created_by"]) != actor_id
                ):
                    raise ExperimentNotFoundError()
                if parent["kind"] != "sandbox":
                    raise _domain_422("parentRunId", "在线派生重跑只能挂接在线沙盒父批次")
                parent_frozen = _parse_json_dict(parent["frozen_spec_text"])
                parent_is_custom = parent_frozen.get("mode") == "custom"
                if question != str(parent["question"]):
                    raise _domain_422("question", "重跑子批次的题面须与父批次冻结题面一致")
                if as_of != parent["as_of"]:
                    raise _domain_422("asOf", "重跑子批次的 asOf 须与父批次冻结日期一致")
                if parent_is_custom != (prepared_custom is not None):
                    raise _domain_422(
                        "customArms", "重跑子批次须沿用父批次 legacy 或 custom 模式"
                    )
                parent_corpus = (
                    parent_frozen.get("corpus")
                    if isinstance(parent_frozen.get("corpus"), Mapping)
                    else {}
                )
                if snapshot_id != str(parent_corpus.get("snapshotId", "")):
                    raise _domain_422(
                        "snapshotId", "重跑子批次 snapshotId 须等于父批次冻结快照标识"
                    )
                if parent_is_custom:
                    parent_arms = parent_frozen.get("customArms")
                    if not isinstance(parent_arms, list) or len(parent_arms) == 0:
                        raise _domain_422("customArms", "父批次缺少冻结 customArms")
                    parent_by_key = {
                        str(a["armKey"]): a
                        for a in parent_arms
                        if isinstance(a, Mapping) and isinstance(a.get("armKey"), str)
                    }
                    req_by_key = {
                        arm["armKey"]: arm for arm in (prepared_custom or [])
                    }
                    if set(parent_by_key) != set(req_by_key):
                        raise _domain_422(
                            "customArms", "重跑子批次 customArms 须与父批次冻结方案集合一致"
                        )
                    for key, req_arm in req_by_key.items():
                        parent_arm = parent_by_key[key]
                        if (
                            str(parent_arm.get("label") or "") != req_arm["label"]
                            or parent_arm.get("scheme") != req_arm["scheme"]
                        ):
                            raise _domain_422(
                                "customArms", "重跑子批次自定义臂标签与方案须与父批次冻结一致"
                            )
                    storage_groups = [
                        str(arm["armKey"])
                        for arm in parent_arms
                        if isinstance(arm, Mapping)
                    ]
                    if rerun_groups is not None:
                        if not set(rerun_groups) <= set(parent_by_key):
                            raise _domain_422(
                                "rerunGroups", "rerunGroups 超出父批次冻结自定义臂范围"
                            )
                        target_storage_groups = list(rerun_groups)
                    else:
                        failed_rows = (
                            (
                                await s.execute(
                                    text(PARENT_FAILED_GROUPS_SQL), {"run_id": parent_run_id}
                                )
                            )
                            .mappings()
                            .all()
                        )
                        failed_set = {str(r["group_code"]) for r in failed_rows}
                        target_storage_groups = [
                            key for key in storage_groups if key in failed_set
                        ]
                        if not target_storage_groups:
                            raise _domain_422(
                                "rerunGroups", "父批次无失败或取消列，请显式指定 rerunGroups"
                            )
                else:
                    if set(groups) != {str(g) for g in parent["groups"]}:
                        raise _domain_422(
                            "groups", "重跑子批次 groups 须与父批次冻结方案集合一致"
                        )
                    storage_groups = list(groups)
                    if rerun_groups is not None:
                        if not set(rerun_groups) <= {str(g) for g in parent["groups"]}:
                            raise _domain_422(
                                "rerunGroups", "rerunGroups 超出父批次冻结方案范围"
                            )
                        target_storage_groups = list(rerun_groups)
                    else:
                        failed_rows = (
                            (
                                await s.execute(
                                    text(PARENT_FAILED_GROUPS_SQL), {"run_id": parent_run_id}
                                )
                            )
                            .mappings()
                            .all()
                        )
                        failed_set = {str(r["group_code"]) for r in failed_rows}
                        target_storage_groups = [
                            g for g in GROUP_ORDER if g in failed_set
                        ]
                        if not target_storage_groups:
                            raise _domain_422(
                                "rerunGroups",
                                "父批次无失败或取消列，请显式指定 rerunGroups",
                            )
                parent_vno = parent_frozen.get("configVersionNo")
                if isinstance(parent_vno, int) and parent_vno > 0:
                    config_version_no = parent_vno
                parent_cfg = parent_frozen.get("configSnapshot")
                if isinstance(parent_cfg, Mapping):
                    config = RagConfig.model_validate(dict(parent_cfg))

            used_llm = int(
                await s.scalar(
                    text(DAILY_USED_LLM_SQL),
                    {"day_start_utc": day_start_utc, "day_end_utc": day_end_utc},
                )
                or 0
            )
            max_llm_calls = len(target_storage_groups)
            limit = int(settings.experiment_daily_llm_call_limit)
            if used_llm + max_llm_calls > limit:
                raise DailyBudgetExceededError(limit, used_llm, max_llm_calls)

            frozen_spec = build_frozen_spec(
                groups=storage_groups,
                target_groups=target_storage_groups,
                custom_arms=prepared_custom if prepared_custom is not None else None,
                as_of=effective_as_of,
                question=question,
                topic_id=topic_id,
                config=config,
                config_version_no=config_version_no,
                corpus_block=corpus_block,
                models_block=None,
                settings=settings,
                parent_frozen=parent_frozen,
                parent_run_id=parent_run_id,
            )
            estimated_calls = int(frozen_spec["budget"]["estimatedCalls"])
            frozen_json = json.dumps(
                frozen_spec, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )

            insert_run_stmt = text(INSERT_RUN_SQL).bindparams(
                bindparam("groups", type_=ARRAY(Text()))
            )
            run_row = (
                (
                    await s.execute(
                        insert_run_stmt,
                        {
                            "kind": "sandbox",
                            "question": question,
                            "groups": list(storage_groups),
                            "as_of": as_of,
                            "frozen_spec": frozen_json,
                            "parent_run_id": parent_run_id,
                            "estimated_calls": estimated_calls,
                            "created_by": actor_id,
                        },
                    )
                )
                .mappings()
                .one()
            )
            new_run_id = int(run_row["id"])

            target_set = set(target_storage_groups)
            run_order = frozen_spec.get("runOrder")
            insert_order = (
                [c for c in run_order if c in target_set]
                if isinstance(run_order, list)
                else list(target_storage_groups)
            )
            for code in insert_order:
                await s.execute(text(INSERT_ITEM_SQL), {"run_id": new_run_id, "group_code": code})

            await _write_audit(
                s,
                actor_id=actor_id,
                action="experiment.create",
                target_type="experiment_run",
                target_id=new_run_id,
                detail={
                    "requestId": request_id,
                    "kind": "sandbox",
                    "status": "queued",
                    "groupCount": len(storage_groups),
                    "targetCount": len(target_storage_groups),
                    "mode": "custom" if prepared_custom is not None else "legacy",
                    "estimatedCalls": estimated_calls,
                    "configVersionNo": config_version_no,
                    "parentRunId": str(parent_run_id) if parent_run_id is not None else None,
                },
            )

            marked = await s.scalar(
                text(OP_MARK_DONE_SQL),
                {
                    "op_id": int(reserved["id"]),
                    "run_id_text": str(new_run_id),
                    "updated_at": reserved["updated_at"],
                    "row_version": str(reserved["row_version"]),
                },
            )
            if marked is None:
                raise ExperimentStoreError("operation key mark done failed")

        if prepared_custom is not None:
            target_labels = sorted(target_storage_groups)
            result_groups: list[str] = []
            custom_out: list[dict[str, Any]] | None = prepared_custom
            mode = "custom"
        else:
            target_labels = sorted(target_storage_groups)
            result_groups = list(groups)
            custom_out = None
            mode = "legacy"
        return CreateResult(
            run_id=new_run_id,
            status="queued",
            kind="sandbox",
            groups=result_groups,
            target_groups=target_labels,
            estimated_calls=estimated_calls,
            config_version_no=int(frozen_spec["configVersionNo"]),
            snapshot_id=str(frozen_spec["corpus"]["snapshotId"]),
            parent_run_id=parent_run_id,
            replayed=False,
            created_at=run_row["created_at"],
            mode=mode,
            custom_arms=custom_out,
        )

    async def cancel_experiment(
        self, *, run_id: int, actor_id: int, request_id: str
    ) -> CancelResult:
        async with _session_tx(self._session, rr=False) as s:
            await _run_advisory_lock(s, run_id)
            run_row = (
                (await s.execute(text(CANCEL_LOCK_RUN_SQL), {"run_id": run_id}))
                .mappings()
                .one_or_none()
            )
            if run_row is None or (
                run_row["kind"] == "sandbox" and int(run_row["created_by"]) != actor_id
            ):
                raise ExperimentNotFoundError()
            old_status = str(run_row["status"])
            if run_row["kind"] != "sandbox" or old_status in TERMINAL_RUN_STATUSES:
                counts = (
                    (await s.execute(text(RUN_ITEM_COUNTS_SQL), {"run_id": run_id}))
                    .mappings()
                    .one()
                )
                return CancelResult(
                    run_id=run_id,
                    status=old_status,
                    previous_status=old_status,
                    cancelled_count=0,
                    total_cancelled_count=int(counts["cancelled"]),
                    succeeded_count=int(counts["succeeded"]),
                    failed_count=int(counts["failed"]),
                    changed=False,
                    revision=int(run_row["revision"]),
                    finished_at=run_row["finished_at"],
                    updated_at=run_row["updated_at"],
                    cancelled_item_ids=[],
                )

            cancelled_rows = (
                (await s.execute(text(CANCEL_ITEMS_SQL), {"run_id": run_id})).mappings().all()
            )
            cancelled_ids = [int(r["id"]) for r in cancelled_rows]
            counts_row = (
                (await s.execute(text(RUN_ITEM_COUNTS_SQL), {"run_id": run_id})).mappings().one()
            )
            new_status = resolve_run_status(
                old_status=old_status,  # type: ignore[arg-type]
                item_count=int(counts_row["item_count"]),
                succeeded=int(counts_row["succeeded"]),
                failed=int(counts_row["failed"]),
                cancelled=int(counts_row["cancelled"]),
                non_terminal=int(counts_row["non_terminal"]),
                cancel_requested=True,
            )
            upd_row = (
                (
                    await s.execute(
                        text(RUN_UPDATE_AGGREGATE_SQL), {"new_status": new_status, "run_id": run_id}
                    )
                )
                .mappings()
                .one()
            )
            await _write_audit(
                s,
                actor_id=actor_id,
                action="experiment.cancel",
                target_type="experiment_run",
                target_id=run_id,
                detail={
                    "requestId": request_id,
                    "previousStatus": old_status,
                    "status": new_status,
                    "cancelledCount": len(cancelled_ids),
                    "succeededCount": int(counts_row["succeeded"]),
                    "failedCount": int(counts_row["failed"]),
                    "revision": int(upd_row["revision"]),
                },
            )
            return CancelResult(
                run_id=run_id,
                status=str(upd_row["new_status"]),
                previous_status=old_status,
                cancelled_count=len(cancelled_ids),
                total_cancelled_count=int(counts_row["cancelled"]),
                succeeded_count=int(counts_row["succeeded"]),
                failed_count=int(counts_row["failed"]),
                changed=True,
                revision=int(upd_row["revision"]),
                finished_at=upd_row["finished_at"],
                updated_at=upd_row["updated_at"],
                cancelled_item_ids=cancelled_ids,
            )

    async def create_rating(
        self,
        *,
        run_id: int,
        item_id: int,
        actor_id: int,
        verdict: str,
        reason: str,
        scores_dict: dict[str, int] | None,
        if_match: int | None,
        request_id: str,
    ) -> tuple[dict[str, Any], bool]:
        scores_json = (
            json.dumps(scores_dict, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            if scores_dict is not None
            else None
        )
        async with _session_tx(self._session, rr=False) as s:
            await _run_advisory_lock(s, run_id)
            run_row = (
                (
                    await s.execute(
                        text(RATING_LOCK_RUN_SQL), {"run_id": run_id, "actor_id": actor_id}
                    )
                )
                .mappings()
                .one_or_none()
            )
            if run_row is None:
                raise ExperimentNotFoundError()
            item_row = (
                (await s.execute(text(RATING_LOCK_ITEM_SQL), {"item_id": item_id}))
                .mappings()
                .one_or_none()
            )
            if item_row is None or int(item_row["run_id"]) != run_id:
                raise ExperimentNotFoundError(item=True)
            if item_row["status"] != "succeeded":
                raise InvalidItemStateError(item_id, str(item_row["status"]))

            existing = (
                (
                    await s.execute(
                        text(RATING_FIND_MINE_SQL), {"item_id": item_id, "actor_id": actor_id}
                    )
                )
                .mappings()
                .one_or_none()
            )

            is_new = False
            if existing is None:
                if if_match is not None and if_match != 1:
                    raise RatingRevisionConflictError(0, item_id)
                rating_row = (
                    (
                        await s.execute(
                            text(RATING_INSERT_SQL),
                            {
                                "item_id": item_id,
                                "reviewer_id": actor_id,
                                "verdict": verdict,
                                "reason": reason,
                                "scores": scores_json,
                            },
                        )
                    )
                    .mappings()
                    .one()
                )
                is_new = True
            else:
                same = (
                    str(existing["verdict"]) == verdict
                    and str(existing["reason"]) == reason
                    and _norm_scores(existing["scores_text"]) == scores_dict
                )
                if same:
                    return dict(existing), False
                if if_match is None:
                    raise _domain_400_if_match_missing()
                if if_match != int(existing["revision"]):
                    raise RatingRevisionConflictError(int(existing["revision"]), item_id)
                rating_row_opt = (
                    (
                        await s.execute(
                            text(RATING_UPDATE_CAS_SQL),
                            {
                                "rating_id": int(existing["id"]),
                                "item_id": item_id,
                                "actor_id": actor_id,
                                "verdict": verdict,
                                "reason": reason,
                                "scores": scores_json,
                                "expected_revision": if_match,
                            },
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if rating_row_opt is None:
                    raise RatingRevisionConflictError(int(existing["revision"]), item_id)
                rating_row = rating_row_opt

            is_arbitration = False
            if is_new:
                reviewers = (
                    (await s.execute(text(RATING_REVIEWERS_ORDER_SQL), {"item_id": item_id}))
                    .mappings()
                    .all()
                )
                if (
                    len(reviewers) == 3
                    and int(reviewers[2]["reviewer_id"]) == actor_id
                    and item_row["final_verdict"] is None
                ):
                    updated = await s.scalar(
                        text(ITEM_WRITE_FINAL_VERDICT_SQL), {"verdict": verdict, "item_id": item_id}
                    )
                    if updated is None:
                        raise ExperimentStoreError("arbitration final_verdict write failed")
                    is_arbitration = True

            prev_rev = None if is_new else int(existing["revision"])
            await _write_audit(
                s,
                actor_id=actor_id,
                action="experiment.rate",
                target_type="experiment_rating",
                target_id=int(rating_row["id"]),
                detail={
                    "requestId": request_id,
                    "runId": str(run_id),
                    "itemId": str(item_id),
                    "revision": int(rating_row["revision"]),
                    "previousRevision": prev_rev,
                    "operation": "create" if is_new else "update",
                    "isArbitration": is_arbitration,
                },
            )
            return dict(rating_row), is_new


def _domain_400_if_match_missing() -> ExperimentDomainError:
    return ExperimentDomainError(
        400,
        "BAD_REQUEST",
        "修改已有评分必须携带 If-Match 当前评分 revision",
        [{"field": "If-Match", "message": "修改已有评分必须携带当前评分 revision"}],
    )


async def unlock_offline_run(
    session: AsyncSession, *, run_id: int, actor_id: int, reason: str, request_id: str
) -> dict[str, Any]:
    """内部受控解封函数（不挂 HTTP 路由）：双人评分与必要仲裁全部满足才写 unlocked_at。"""

    cleaned_reason = reason.strip()
    if not 1 <= len(cleaned_reason) <= 300:
        raise ValueError("解封理由长度须为 1～300 字")
    async with _session_tx(session, rr=False) as s:
        await _run_advisory_lock(s, run_id)
        row = (
            (await s.execute(text(UNLOCK_INTERNAL_PRECHECK_SQL), {"run_id": run_id}))
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ExperimentNotFoundError()
        frozen = _parse_json_dict(row["frozen_spec_text"])
        if row["kind"] != "offline" or frozen.get("blind") is not True:
            return dict(row)
        if row["unlocked_at"] is not None:
            return dict(row)
        if row["status"] not in ("succeeded", "partial_failed"):
            raise UnlockPreconditionError("离线批次状态非成功或部分成功终态，不能解封")

        succ_items = (
            (await s.execute(text(UNLOCK_SUCCEEDED_ITEMS_SQL), {"run_id": run_id})).mappings().all()
        )
        for item in succ_items:
            verdict_rows = (
                (await s.execute(text(UNLOCK_TOP2_VERDICTS_SQL), {"item_id": int(item["id"])}))
                .mappings()
                .all()
            )
            if len(verdict_rows) < 2:
                raise UnlockPreconditionError("存在双人独立评分未完成的明细，不能解封")
            v0 = str(verdict_rows[0]["verdict"])
            v1 = str(verdict_rows[1]["verdict"])
            if v0 != v1 and item["final_verdict"] is None:
                raise UnlockPreconditionError("存在分歧评分尚未完成第三人仲裁的明细，不能解封")

        upd = (
            (await s.execute(text(UNLOCK_INTERNAL_UPDATE_SQL), {"run_id": run_id}))
            .mappings()
            .one_or_none()
        )
        if upd is None:
            raise UnlockPreconditionError("批次解封条件已被并发修改")
        await _write_audit(
            s,
            actor_id=actor_id,
            action="experiment.unlock",
            target_type="experiment_run",
            target_id=run_id,
            detail={
                "requestId": request_id,
                "ratedItemCount": len(succ_items),
                "revision": int(upd["revision"]),
            },
        )
        return dict(upd)


class ExperimentExecutionStore:
    """后台 Worker / 执行器仓储（每次调用开启独立短 session，不与请求 session 混用）。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory

    async def claim_queued_items(self, *, limit: int, lease_seconds: float) -> list[dict[str, Any]]:
        from uuid import uuid4

        async with _factory_tx(self._factory, rr=False) as s:
            await s.execute(text(CLAIM_GLOBAL_LOCK_SQL))
            candidates = (
                (await s.execute(text(CLAIM_CANDIDATES_SQL), {"limit": limit})).mappings().all()
            )
            if not candidates:
                return []
            run_ids = sorted({int(r["run_id"]) for r in candidates})
            lock_parents = text(LOCK_PARENT_RUNS_FOR_CLAIM_SQL).bindparams(
                bindparam("run_ids", type_=ARRAY(BigInteger()))
            )
            parents = (await s.execute(lock_parents, {"run_ids": run_ids})).mappings().all()
            locked_run_ids = {int(r["id"]) for r in parents}

            claimed: list[dict[str, Any]] = []
            for cand in candidates:
                if int(cand["run_id"]) not in locked_run_ids:
                    continue
                lease_id = uuid4()
                row = (
                    (
                        await s.execute(
                            text(CLAIM_ONE_ITEM_SQL),
                            {
                                "item_id": int(cand["item_id"]),
                                "run_id": int(cand["run_id"]),
                                "lease_owner": str(lease_id),
                                "lease_secs": float(lease_seconds),
                            },
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is not None:
                    entry = dict(row)
                    entry["lease_owner"] = str(lease_id)
                    claimed.append(entry)

            touched_runs = sorted({int(r["run_id"]) for r in claimed})
            for rid in touched_runs:
                await s.execute(text(RUN_QUEUED_TO_RUNNING_SQL), {"run_id": rid})
            return claimed

    async def renew_lease(self, *, item_id: int, lease_owner: str, lease_seconds: float) -> bool:
        async with _factory_tx(self._factory, rr=False) as s:
            row = await s.scalar(
                text(HEARTBEAT_RENEW_SQL),
                {
                    "item_id": item_id,
                    "lease_owner": lease_owner,
                    "lease_secs": float(lease_seconds),
                },
            )
            return row is not None

    async def get_item_execution_context(
        self, *, item_id: int, lease_owner: str
    ) -> dict[str, Any] | None:
        async with _factory_tx(self._factory, rr=True, ro=True) as s:
            row = (
                (await s.execute(text(ITEM_EXEC_CONTEXT_SQL), {"item_id": item_id}))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        if row["item_status"] != "running" or str(row["lease_owner_text"]) != str(lease_owner):
            return None
        return {
            "item_id": int(row["item_id"]),
            "run_id": int(row["run_id"]),
            "group_code": str(row["group_code"]),
            "question": str(row["question"]),
            "frozen_spec": json.loads(str(row["frozen_spec_text"])),
        }

    async def finalize_item(
        self,
        *,
        item_id: int,
        run_id: int,
        lease_owner: str,
        success: bool,
        outcome: str | None,
        visible_answer: str,
        error_code: str | None,
        citations_snapshot_json: str,
        stage_metrics_json: str,
        request_id: str,
    ) -> bool:
        async with _factory_tx(self._factory, rr=False) as s:
            await _run_advisory_lock(s, run_id)
            sql = FINALIZE_ITEM_SUCCESS_SQL if success else FINALIZE_ITEM_FAILED_SQL
            row = (
                (
                    await s.execute(
                        text(sql),
                        {
                            "item_id": item_id,
                            "run_id": run_id,
                            "lease_owner": lease_owner,
                            "outcome": outcome,
                            "visible_answer": visible_answer,
                            "citations_snapshot": citations_snapshot_json,
                            "stage_metrics": stage_metrics_json,
                            "error_code": error_code,
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                return False
            await _recompute_run_in_tx(
                s,
                run_id=run_id,
                cancel_requested=False,
                request_id=request_id,
                actor_id=None,
                write_finish_audit=True,
            )
            return True

    async def reap_expired_items(
        self, *, limit: int = 10, request_id: str = "system-reaper"
    ) -> int:
        async with _factory_tx(self._factory, rr=True, ro=True) as s:
            pairs = (
                (await s.execute(text(REAP_CANDIDATE_IDS_SQL), {"limit": limit})).mappings().all()
            )
        reaped = 0
        patch_json = json.dumps(
            {
                "errorMessage": "执行进程失联或租约超时，未自动重跑模型",
                "reapedAfterLeaseExpiry": True,
            },
            ensure_ascii=False,
        )
        for pair in pairs:
            iid = int(pair["item_id"])
            rid = int(pair["run_id"])
            async with _factory_tx(self._factory, rr=False) as s:
                await _run_advisory_lock(s, rid)
                row = (
                    (
                        await s.execute(
                            text(REAP_ONE_CAS_SQL),
                            {"item_id": iid, "metrics_patch": patch_json},
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if row is None:
                    continue
                await _recompute_run_in_tx(
                    s,
                    run_id=rid,
                    cancel_requested=False,
                    request_id=request_id,
                    actor_id=None,
                    write_finish_audit=True,
                )
                await _write_audit(
                    s,
                    actor_id=None,
                    action="experiment.reap",
                    target_type="experiment_item",
                    target_id=iid,
                    detail={
                        "requestId": request_id,
                        "errorCode": "UNAVAILABLE",
                        "revision": int(row["revision"]),
                    },
                )
                reaped += 1
        return reaped

    async def unlock_offline_run(
        self, *, run_id: int, actor_id: int, reason: str, request_id: str
    ) -> dict[str, Any]:
        try:
            async with self._factory() as session:
                return await unlock_offline_run(
                    session,
                    run_id=run_id,
                    actor_id=actor_id,
                    reason=reason,
                    request_id=request_id,
                )
        except _PASSTHROUGH:
            raise
        except _STORE_CAUGHT as exc:
            raise ExperimentStoreError("experiment unlock storage failure") from exc
