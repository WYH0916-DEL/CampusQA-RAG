"""FR-A13 隔离实验臂执行器：只读检索 + 事务外模型调用，仅产出三表快照结果。"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Mapping, Sequence
from contextlib import aclosing, suppress
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx
from campusqa_shared.llm.llm_errors import LlmError
from campusqa_shared.llm.llm_types import LlmStreamEventType
from campusqa_shared.model_route_runtime import (
    build_primary_route_config,
    serialize_model_attempts,
)
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.context import build_context_window
from campusqa_shared.rag.contracts import EvidenceCandidate, SemanticFrame
from campusqa_shared.rag.controlled import NO_EVIDENCE_REPLY, UNSUPPORTED_REPLY
from campusqa_shared.rag.embeddings import (
    EmbeddingUnavailableError,
    LocalHashEmbedding,
)
from campusqa_shared.rag.frame import FrameResolver
from campusqa_shared.rag.generate import build_prompt_messages
from campusqa_shared.rag.policy import BasicPolicyJudge, classify_scope_question
from campusqa_shared.rag.rerank import (
    RerankDegradedFailure,
    RerankUnavailableError,
    UnavailableReranker,
    apply_experiment_rerank,
    apply_rerank,
)
from campusqa_shared.rag.retrieve import (
    fulltext_search_sa,
    rrf_fuse,
    vector_search_sa,
)
from campusqa_shared.rag.sentence import SentenceBuffer, relabel_sentence
from campusqa_shared.rag.trace_summary import snapshot_route_hits
from campusqa_shared.rag.verify import GroundingVerifier, decide_final_outcome
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.experiments.constants import (
    CUSTOM_SCHEMA_VERSION,
    ERROR_MESSAGES,
    STAGE_ORDER,
)
from app.modules.experiments.freeze import corpus_state_from_rows
from app.modules.experiments.repository import CORPUS_SNAPSHOT_SQL

logger = logging.getLogger(__name__)
_LABEL_SCAN_RE = re.compile(r"\[(\d+)\]")


@dataclass(frozen=True, slots=True)
class ArmRunResult:
    success: bool
    outcome: str | None
    visible_answer: str
    error_code: str | None
    citations_snapshot: dict[str, Any]
    stage_metrics: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ArmSpec:
    """请求级自定义臂执行上下文，不依赖或修改全局 Settings/env。"""

    arm_key: str
    label: str
    mode: str = "custom"
    scheme: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = CUSTOM_SCHEMA_VERSION


def arm_spec_from_frozen(frozen: Mapping[str, Any], arm_key: str) -> ArmSpec | None:
    if frozen.get("mode") != "custom":
        return None
    raw_arms = frozen.get("customArms")
    if not isinstance(raw_arms, list):
        return None
    for raw in raw_arms:
        if not isinstance(raw, Mapping) or str(raw.get("armKey")) != str(arm_key):
            continue
        scheme = raw.get("scheme")
        if not isinstance(scheme, Mapping):
            return None
        return ArmSpec(
            arm_key=str(raw.get("armKey") or ""),
            label=str(raw.get("label") or raw.get("armKey") or ""),
            mode="custom",
            scheme=dict(scheme),
            schema_version=str(
                frozen.get("customSchemaVersion") or CUSTOM_SCHEMA_VERSION
            ),
        )
    return None


class ActiveExperimentRegistry:
    """进程内明细取消事件注册表（跨进程取消仍由数据库 CAS 兜底）。"""

    def __init__(self) -> None:
        self._events: dict[int, tuple[str, asyncio.Event]] = {}

    def register(self, item_id: int, lease_owner: str) -> asyncio.Event:
        ev = asyncio.Event()
        self._events[item_id] = (str(lease_owner), ev)
        return ev

    def unregister(self, item_id: int, lease_owner: str) -> None:
        current = self._events.get(item_id)
        if current is not None and current[0] == str(lease_owner):
            self._events.pop(item_id, None)

    def request_cancel(self, item_ids: Sequence[int]) -> int:
        count = 0
        for iid in item_ids:
            pair = self._events.get(int(iid))
            if pair is not None:
                pair[1].set()
                count += 1
        return count


class PostgresArmSearcher:
    """只读检索与语料快照查询（每次调用使用独立短 AsyncSession）。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory

    async def _corpus_state(self, session: AsyncSession) -> dict[str, Any]:
        rows = (await session.execute(text(CORPUS_SNAPSHOT_SQL))).mappings().all()
        return corpus_state_from_rows(rows)

    async def vector_query(
        self,
        *,
        query_vector: Sequence[float],
        model_id: str,
        similarity_threshold: float,
        effective_date: date,
        topic_id: int | None,
        audience: str | None,
        grade: int | None,
        campus: str | None,
        limit: int = 50,
    ) -> tuple[list[EvidenceCandidate], str]:
        async with self._factory() as session:
            async with session.begin():
                await session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                state = await self._corpus_state(session)
                hits = await vector_search_sa(
                    session,
                    query_vector=query_vector,
                    model_id=model_id,
                    similarity_threshold=similarity_threshold,
                    effective_date=effective_date,
                    explicit_topic_id=topic_id,
                    audience=audience,
                    grade=grade,
                    campus=campus,
                    limit=limit,
                )
                return hits, str(state["snapshotId"])

    async def fulltext_query(
        self,
        *,
        query_text: str,
        effective_date: date,
        topic_id: int | None,
        audience: str | None,
        grade: int | None,
        campus: str | None,
        limit: int = 50,
    ) -> tuple[list[EvidenceCandidate], str]:
        async with self._factory() as session:
            async with session.begin():
                await session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                state = await self._corpus_state(session)
                hits = await fulltext_search_sa(
                    session,
                    query_text=query_text,
                    effective_date=effective_date,
                    explicit_topic_id=topic_id,
                    audience=audience,
                    grade=grade,
                    campus=campus,
                    limit=limit,
                )
                return hits, str(state["snapshotId"])


def build_candidates_snapshot(
    *,
    arm_group_code: str,
    pool: Sequence[EvidenceCandidate],
    selected: Sequence[EvidenceCandidate],
    route_snap: Mapping[int, Mapping[str, Any]],
    policy_kept_ids: set[int],
    rerank_scores: Mapping[int, float] | None,
    rank_kind: str,
    rerank_threshold: float | None = None,
    rerank_ran: bool = False,
    rerank_engine: str | None = None,
    scheme_version: str | None = None,
    bm25_alpha: float | None = None,
) -> list[dict[str, Any]]:
    """按 6.3 规则生成前 20 候选快照（纯函数，名次取快照防原地合并污染）。"""

    selected_rank_map = {int(c.chunk_id): idx for idx, c in enumerate(selected, start=1)}
    out: list[dict[str, Any]] = []
    for rank, cand in enumerate(pool[:20], start=1):
        cid = int(cand.chunk_id)
        input_rank = selected_rank_map.get(cid)
        kept = input_rank is not None
        policy_excluded = cid not in policy_kept_ids

        if arm_group_code == "B":
            vec_rank: int | None = None
            vec_score: float | None = None
            text_rank = cand.fulltext_rank
            text_score = cand.fulltext_score
            rrf_score: float | None = None
            r_score: float | None = None
        elif arm_group_code == "C":
            vec_rank = cand.vector_rank
            vec_score = cand.vector_score
            text_rank = None
            text_score = None
            rrf_score = None
            r_score = None
        else:
            snap = route_snap.get(cid, {})
            vec_rank = snap.get("vecRank")
            vec_score = snap.get("vecScore")
            text_rank = snap.get("textRank")
            text_score = snap.get("textScore")
            rrf_score = float(cand.rrf_score)
            r_score = rerank_scores.get(cid) if rerank_scores is not None else None

        if kept:
            drop_reason: str | None = None
        elif policy_excluded:
            drop_reason = "policy_filter"
        elif (
            rerank_ran
            and rerank_scores is not None
            and cid in rerank_scores
            and rerank_threshold is not None
            and rerank_scores[cid] < rerank_threshold
        ):
            drop_reason = "rerank_threshold_cutoff"
        else:
            drop_reason = "topk_cutoff"

        out.append(
            {
                "chunkId": str(cid),
                "documentId": str(int(cand.document_id)),
                "versionNo": int(cand.version_no),
                "docTitle": str(cand.doc_title),
                "sectionTitle": cand.section_title,
                "pageNo": cand.page_no,
                "pageEnd": cand.page_end,
                "content": str(cand.content)[:20000],
                "excerpt": cand.excerpt(),
                "rank": rank,
                "rankKind": rank_kind,
                "vecRank": vec_rank,
                "vecScore": vec_score,
                "textRank": text_rank,
                "textScore": text_score,
                "rrfScore": rrf_score,
                "rerankScore": r_score,
                "policyExcluded": policy_excluded,
                "kept": kept,
                "inputRank": input_rank,
                "dropReason": drop_reason,
                "rerankEngine": rerank_engine,
                "schemeVersion": scheme_version,
                "bm25Alpha": bm25_alpha,
            }
        )
    return out


def build_baseline_citations(
    raw_text: str, selected: Sequence[EvidenceCandidate]
) -> list[dict[str, Any]]:
    """B～E 未句级校验臂：按正文首次出现的合法 [n] 角标生成映射引用。"""

    seen: set[int] = set()
    citations: list[dict[str, Any]] = []
    for match in _LABEL_SCAN_RE.finditer(raw_text):
        n = int(match.group(1))
        if n in seen or not (1 <= n <= len(selected)):
            continue
        seen.add(n)
        cand = selected[n - 1]
        citations.append(
            {
                "rank": n,
                "chunkId": cand.chunk_id,
                "documentId": cand.document_id,
                "versionNo": cand.version_no,
                "score": cand.rerank_score,
                "verified": False,
            }
        )
    return citations


class _MetricsBuilder:
    def __init__(self, *, group_code: str, frozen: Mapping[str, Any], settings: Any) -> None:
        self.group_code = group_code
        self.frozen = frozen
        self.settings = settings
        self.t_start = time.monotonic()
        self.stages: dict[str, dict[str, Any]] = {
            name: {"stage": name, "status": "unknown", "ms": None, "reason": "stage_not_recorded"}
            for name in STAGE_ORDER
        }
        self.retrieval: dict[str, Any] = {
            "vectorExecuted": False,
            "fulltextExecuted": False,
            "vectorCount": None,
            "fulltextCount": None,
            "rrfTopCount": None,
            "policyExcludedCount": None,
            "embeddingModelId": None,
            "embeddingSpaceMatched": None,
        }
        self.rerank: dict[str, Any] = {
            "executed": False,
            "threshold": None,
            "beforeCount": None,
            "keptCount": None,
            "modelId": None,
            "engine": None,
            "schemeVersion": None,
            "bm25Alpha": None,
        }
        self.verify: dict[str, Any] = {
            "executed": False,
            "passedCount": None,
            "blockedCount": None,
            "blockedReasons": {},
        }
        self.usage: dict[str, Any] = {
            "promptTokens": None,
            "completionTokens": None,
            "totalTokens": None,
        }
        self.first_token_ms: int | None = None
        self.first_sentence_ms: int | None = None
        self.first_raw_token_ms: int | None = None
        self.model_actual: str | None = None
        self.model_route_name: str | None = None
        self.model_attempts: list[dict[str, Any]] = []
        self.frame_effective: dict[str, Any] = {
            "topicId": None,
            "audience": None,
            "grade": None,
            "campus": None,
            "matter": None,
            "asOf": str(frozen.get("asOf")),
        }
        self.corpus_drifted: bool | None = None
        self.corpus_drift_snapshot_id: str | None = None
        self.custom_error_message: str | None = None

    def ms_now(self, t0: float) -> int:
        return max(0, int((time.monotonic() - t0) * 1000))

    def set_stage(self, name: str, status: str, ms: int | None, reason: str | None = None) -> None:
        self.stages[name] = {"stage": name, "status": status, "ms": ms, "reason": reason}

    def skip_remaining(
        self, after_name: str, *, reason: str, not_applicable: set[str] | None = None
    ) -> None:
        after_idx = STAGE_ORDER.index(after_name)
        na = not_applicable or set()
        for name in STAGE_ORDER[after_idx + 1 :]:
            if name in na:
                self.set_stage(name, "not_applicable", None, "arm_stage_not_applicable")
            else:
                self.set_stage(name, "skipped", None, reason)

    def citations_dict(
        self,
        *,
        chain_mode: str,
        outcome_basis: str | None,
        sentence_verification: str,
        citation_semantics: str,
        rank_kind: str,
        candidates: list[dict[str, Any]],
        citations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "chainMode": chain_mode,
            "outcomeBasis": outcome_basis,
            "sentenceVerification": sentence_verification,
            "citationSemantics": citation_semantics,
            "evidenceApplicable": self.group_code != "A",
            "rankKind": rank_kind,
            "candidates": candidates if self.group_code != "A" else [],
            "citations": citations,
        }

    def build_metrics(self, *, failed: bool = False) -> dict[str, Any]:
        from app.modules.experiments.constants import compute_actual_cost

        latency = self.ms_now(self.t_start)
        cost_amount = compute_actual_cost(
            self.usage["promptTokens"],
            self.usage["completionTokens"],
            input_price=self.settings.experiment_llm_input_price_per_million,
            output_price=self.settings.experiment_llm_output_price_per_million,
        )
        error_message = None
        if failed:
            # error_code 由调用方通过 custom_error_message 或默认映射给出
            error_message = self.custom_error_message
        return {
            "stages": [self.stages[name] for name in STAGE_ORDER],
            "retrieval": self.retrieval,
            "rerank": self.rerank,
            "verify": self.verify,
            "latencyMs": latency,
            "firstTokenMs": self.first_token_ms,
            "firstSentenceMs": self.first_sentence_ms,
            "firstRawTokenMs": self.first_raw_token_ms,
            "usage": self.usage,
            "cost": {
                "currency": "CNY",
                "amount": cost_amount,
                "inputUnitPrice": self.settings.experiment_llm_input_price_per_million,
                "outputUnitPrice": self.settings.experiment_llm_output_price_per_million,
                "priceDate": self.settings.experiment_llm_price_date,
            },
            "modelRequested": self.frozen.get("models", {}).get("modelId"),
            "modelActual": self.model_actual,
            "modelRouteName": self.model_route_name,
            "modelAttempts": self.model_attempts,
            "frameEffective": self.frame_effective,
            "clarifyRuleVersion": self.frozen.get("clarifyRuleVersion"),
            "corpusDrifted": self.corpus_drifted,
            "corpusDriftSnapshotId": self.corpus_drift_snapshot_id
            if self.corpus_drifted is True
            else None,
            "errorMessage": error_message,
        }


def _is_rerank_arm(group_code: str) -> bool:
    return group_code in ("E", "F")


def _uses_vector(group_code: str) -> bool:
    return group_code in ("C", "D", "E", "F")


def _uses_fulltext(group_code: str) -> bool:
    return group_code in ("B", "D", "E", "F")


def _rank_kind_of(group_code: str) -> str:
    if group_code == "B":
        return "single_fulltext"
    if group_code == "C":
        return "single_vector"
    return "fusion_rrf"


def _chain_mode_of(group_code: str) -> str:
    return "verified_full" if group_code == "F" else "baseline_unverified"


async def _close_router_quiet(router: Any) -> None:
    close = getattr(router, "aclose", None)
    if close is None:
        return
    try:
        with suppress(Exception), asyncio.timeout(3.0):
            await close()
    except Exception:
        pass


class ExperimentArmRunner:
    """实验隔离执行器：直接编排共享 RAG 原语与模型端口，不写任何线上业务表。"""

    def __init__(
        self,
        searcher: PostgresArmSearcher,
        settings: Any,
        *,
        embedder: Any | None = None,
        reranker: Any | None = None,
        llm_transport: httpx.AsyncBaseTransport | None = None,
        router_factory: Any | None = None,
    ) -> None:
        self._searcher = searcher
        self._settings = settings
        self._embedder = embedder or LocalHashEmbedding()
        self._reranker = reranker or UnavailableReranker()
        self._llm_transport = llm_transport
        self._router_factory = router_factory

    def _failed_result(
        self,
        *,
        group_code: str,
        mb: _MetricsBuilder,
        error_code: str,
        visible_answer: str = "",
        candidates: list[dict[str, Any]] | None = None,
        chain_mode: str | None = None,
    ) -> ArmRunResult:
        c_mode = chain_mode or _chain_mode_of(group_code)
        r_kind = _rank_kind_of(group_code)
        cs = mb.citations_dict(
            chain_mode=c_mode,
            outcome_basis=None,
            sentence_verification="applied"
            if (group_code == "F" and mb.verify["executed"])
            else ("not_applied" if c_mode != "verified_full" else "not_run"),
            citation_semantics="none",
            rank_kind=r_kind,
            candidates=candidates or [],
            citations=[],
        )
        mb.custom_error_message = ERROR_MESSAGES.get(error_code, "实验执行失败")
        metrics = mb.build_metrics(failed=True)
        return ArmRunResult(
            success=False,
            outcome=None,
            visible_answer=visible_answer,
            error_code=error_code,
            citations_snapshot=cs,
            stage_metrics=metrics,
        )

    async def run_one(
        self,
        *,
        question: str,
        group_code: str | None = None,
        arm_spec: ArmSpec | None = None,
        frozen: Mapping[str, Any],
        cancel_event: asyncio.Event,
        request_id: str,
    ) -> ArmRunResult:
        if (group_code is None) == (arm_spec is None):
            raise ValueError("run_one 必须且只能提供 group_code 或 arm_spec 之一")
        try:
            async with asyncio.timeout(float(self._settings.experiment_item_timeout_seconds)):
                return await self._run_inner(
                    question=question,
                    group_code=group_code,
                    arm_spec=arm_spec,
                    frozen=frozen,
                    cancel_event=cancel_event,
                    request_id=request_id,
                )
        except TimeoutError:
            if arm_spec is not None:
                return self._timeout_fallback_custom(arm_spec, frozen)
            assert group_code is not None
            return self._timeout_fallback(group_code, frozen)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "experiment arm unexpected failure type=%s item_group=%s",
                type(exc).__name__,
                arm_spec.arm_key if arm_spec is not None else group_code,
            )
            if arm_spec is not None:
                return self._fallback_by_exception_custom(arm_spec, frozen)
            assert group_code is not None
            return self._fallback_by_exception(group_code, frozen, "UNAVAILABLE")

    def _timeout_fallback(self, group_code: str, frozen: Mapping[str, Any]) -> ArmRunResult:
        mb = _MetricsBuilder(group_code=group_code, frozen=frozen, settings=self._settings)
        for name in STAGE_ORDER:
            mb.set_stage(name, "unknown", None, "stage_not_recorded")
        mb.set_stage("scope", "completed", None, None)
        mb.set_stage("retrieve", "error", 0, "experiment_timeout")
        mb.set_stage(
            "rerank",
            "skipped" if _is_rerank_arm(group_code) else "not_applicable",
            None,
            "upstream_timeout",
        )
        mb.set_stage("generate", "skipped", None, "experiment_timeout")
        mb.set_stage(
            "verify",
            "skipped" if group_code == "F" else "not_applicable",
            None,
            "experiment_timeout",
        )
        return self._failed_result(group_code=group_code, mb=mb, error_code="EXPERIMENT_TIMEOUT")

    def _fallback_by_exception(
        self, group_code: str, frozen: Mapping[str, Any], code: str
    ) -> ArmRunResult:
        mb = _MetricsBuilder(group_code=group_code, frozen=frozen, settings=self._settings)
        mb.set_stage("scope", "completed", None, None)
        mb.set_stage("retrieve", "error", 0, "unexpected_failure")
        mb.set_stage(
            "rerank",
            "skipped" if _is_rerank_arm(group_code) else "not_applicable",
            None,
            "upstream_failure",
        )
        mb.set_stage("generate", "skipped", None, "upstream_failure")
        mb.set_stage(
            "verify", "skipped" if group_code == "F" else "not_applicable", None, "upstream_failure"
        )
        return self._failed_result(group_code=group_code, mb=mb, error_code=code)

    def _timeout_fallback_custom(
        self, arm: ArmSpec, frozen: Mapping[str, Any]
    ) -> ArmRunResult:
        mb = _MetricsBuilder(group_code=arm.arm_key, frozen=frozen, settings=self._settings)
        for name in STAGE_ORDER:
            mb.set_stage(name, "unknown", None, "stage_not_recorded")
        mb.set_stage("scope", "completed", None, None)
        mb.set_stage("retrieve", "error", 0, "experiment_timeout")
        engine = str(arm.scheme.get("rerankEngine") or "disabled")
        mb.set_stage(
            "rerank",
            "skipped" if engine != "disabled" else "not_applicable",
            None,
            "upstream_timeout",
        )
        mb.set_stage("generate", "skipped", None, "experiment_timeout")
        mb.set_stage("verify", "not_applicable", None, "custom_arm_no_sentence_verify")
        return self._failed_result(
            group_code=arm.arm_key, mb=mb, error_code="EXPERIMENT_TIMEOUT"
        )

    def _fallback_by_exception_custom(
        self, arm: ArmSpec, frozen: Mapping[str, Any]
    ) -> ArmRunResult:
        mb = _MetricsBuilder(group_code=arm.arm_key, frozen=frozen, settings=self._settings)
        mb.set_stage("scope", "completed", None, None)
        mb.set_stage("retrieve", "error", 0, "unexpected_failure")
        engine = str(arm.scheme.get("rerankEngine") or "disabled")
        mb.set_stage(
            "rerank",
            "skipped" if engine != "disabled" else "not_applicable",
            None,
            "upstream_failure",
        )
        mb.set_stage("generate", "skipped", None, "upstream_failure")
        mb.set_stage("verify", "not_applicable", None, "custom_arm_no_sentence_verify")
        return self._failed_result(
            group_code=arm.arm_key, mb=mb, error_code="UNAVAILABLE"
        )

    async def _run_inner(
        self,
        *,
        question: str,
        group_code: str | None,
        arm_spec: ArmSpec | None,
        frozen: Mapping[str, Any],
        cancel_event: asyncio.Event,
        request_id: str,
    ) -> ArmRunResult:
        is_custom = arm_spec is not None
        if not is_custom and group_code == "A":
            assert group_code is not None
            return self._fallback_by_exception(group_code, frozen, "UNAVAILABLE")
        assert arm_spec is not None or group_code is not None
        work_code = arm_spec.arm_key if arm_spec is not None else str(group_code)
        legacy_code = str(group_code) if group_code is not None and arm_spec is None else ""
        full_verify = (not is_custom) and legacy_code == "F"
        custom_engine = (
            str(arm_spec.scheme.get("rerankEngine") or "disabled")
            if arm_spec is not None
            else None
        )
        if custom_engine not in (None, "disabled", "bm25_rrf", "bge_reranker_v2_m3"):
            raise ValueError(f"unsupported custom rerank engine: {custom_engine}")
        custom_alpha = (
            float(arm_spec.scheme.get("bm25Alpha", 0.3))
            if arm_spec is not None and custom_engine == "bm25_rrf"
            else None
        )
        custom_top_k = (
            int(arm_spec.scheme.get("topK", 5)) if arm_spec is not None else None
        )
        mb = _MetricsBuilder(group_code=work_code, frozen=frozen, settings=self._settings)
        r_kind = "fusion_rrf" if is_custom else _rank_kind_of(legacy_code)
        chain_mode = "baseline_unverified" if is_custom else _chain_mode_of(legacy_code)
        cfg = RagConfig.model_validate(frozen["configSnapshot"])
        if is_custom:
            cfg = cfg.model_copy(
                update={
                    "top_k": custom_top_k,
                    "rerank_enabled": custom_engine != "disabled",
                }
            )
        is_rerank_arm = (
            (custom_engine != "disabled") if is_custom else _is_rerank_arm(legacy_code)
        )
        verify_na_reason = (
            "custom_arm_no_sentence_verify" if is_custom else "sentence_verify_only_in_f_arm"
        )
        as_of = date.fromisoformat(str(frozen["asOf"]))

        # 1. scope
        t_scope = time.monotonic()
        scope_res = classify_scope_question(question)
        mb.set_stage("scope", "completed", mb.ms_now(t_scope), None)
        if scope_res == "unsupported":
            for name in STAGE_ORDER[1:]:
                if name == "rerank" and not is_rerank_arm:
                    mb.set_stage(name, "not_applicable", None, "arm_no_rerank")
                elif name == "verify" and not full_verify:
                    mb.set_stage(name, "not_applicable", None, verify_na_reason)
                else:
                    mb.set_stage(name, "skipped", None, "unsupported_scope_short_circuit")
            cs = mb.citations_dict(
                chain_mode=chain_mode,
                outcome_basis="scope_guard",
                sentence_verification="not_applied",
                citation_semantics="none",
                rank_kind=r_kind,
                candidates=[],
                citations=[],
            )
            return ArmRunResult(
                success=True,
                outcome="unsupported",
                visible_answer=UNSUPPORTED_REPLY,
                error_code=None,
                citations_snapshot=cs,
                stage_metrics=mb.build_metrics(),
            )

        # 2. rewrite（纯本地帧与固定上下文窗口）
        t_rw = time.monotonic()
        ctx_cfg = frozen.get("context", {}) if isinstance(frozen.get("context"), Mapping) else {}
        topic_raw = ctx_cfg.get("topicId")
        topic_id = (
            int(topic_raw)
            if isinstance(topic_raw, int) and not isinstance(topic_raw, bool)
            else None
        )
        base_frame = SemanticFrame.from_dict(ctx_cfg.get("baseFrame"))
        resolver = FrameResolver()
        effective_frame, rewritten_query = resolver.resolve_turn(
            content=question,
            explicit_topic_id=None,
            effective_topic_id=topic_id,
            explicit_as_of=as_of,
            user_identity=None,
            base_frame=base_frame,
        )
        fixed_rows: list[dict[str, Any]] = []
        for idx, ft in enumerate(ctx_cfg.get("fixedTurns") or []):
            if isinstance(ft, Mapping):
                fixed_rows.append(
                    {
                        "user_seq": int(ft.get("userSeq") or (idx * 2 + 1)),
                        "assistant_seq": int(idx * 2 + 2),
                        "question": str(ft.get("question") or ""),
                        "answer": str(ft.get("answer") or ""),
                        "outcome": str(ft.get("outcome") or "answered"),
                    }
                )
        context_window = build_context_window(fixed_rows, context_turns=int(cfg.context_turns))
        mb.frame_effective = {
            "topicId": effective_frame.topic_id,
            "audience": effective_frame.audience,
            "grade": effective_frame.grade,
            "campus": effective_frame.campus,
            "matter": effective_frame.matter,
            "asOf": effective_frame.as_of or as_of.isoformat(),
        }
        mb.set_stage("rewrite", "completed", mb.ms_now(t_rw), None)

        vec_exec = True if is_custom else _uses_vector(legacy_code)
        ft_exec = True if is_custom else _uses_fulltext(legacy_code)
        rank_kind = "fusion_rrf" if is_custom else _rank_kind_of(legacy_code)
        mb.retrieval["vectorExecuted"] = vec_exec
        mb.retrieval["fulltextExecuted"] = ft_exec
        mb.retrieval["embeddingModelId"] = getattr(self._embedder, "model_id", None)

        # 3. retrieve（嵌入在无连接时算；检索走各自短只读 session）
        t_ret = time.monotonic()
        frozen_corpus_snap = str(frozen.get("corpus", {}).get("snapshotId", ""))
        if vec_exec and frozen.get("corpus", {}).get("embeddingSpaceMatched") is False:
            mb.retrieval["embeddingSpaceMatched"] = False
            mb.set_stage("retrieve", "error", mb.ms_now(t_ret), "embedding_model_mismatch")
            mb.skip_remaining("retrieve", reason="upstream_stage_failed")
            if not is_rerank_arm:
                mb.set_stage("rerank", "not_applicable", None, "arm_no_rerank")
            if not full_verify:
                mb.set_stage("verify", "not_applicable", None, verify_na_reason)
            return self._failed_result(
                group_code=work_code, mb=mb, error_code="EMBEDDING_MODEL_MISMATCH"
            )

        query_vec: Sequence[float] | None = None
        if vec_exec:
            try:
                query_vec = await self._embedder.embed_query(rewritten_query)
            except (EmbeddingUnavailableError, OSError, TimeoutError):
                mb.set_stage("retrieve", "error", mb.ms_now(t_ret), "embedding_unavailable")
                mb.skip_remaining("retrieve", reason="upstream_stage_failed")
                if not is_rerank_arm:
                    mb.set_stage("rerank", "not_applicable", None, "arm_no_rerank")
                if not full_verify:
                    mb.set_stage("verify", "not_applicable", None, verify_na_reason)
                return self._failed_result(
                    group_code=work_code, mb=mb, error_code="EMBEDDING_UNAVAILABLE"
                )

        async def _vec_call() -> tuple[list[EvidenceCandidate], str]:
            assert query_vec is not None
            return await self._searcher.vector_query(
                query_vector=query_vec,
                model_id=str(getattr(self._embedder, "model_id", "")),
                similarity_threshold=float(cfg.similarity_threshold),
                effective_date=as_of,
                topic_id=topic_id,
                audience=effective_frame.audience,
                grade=effective_frame.grade,
                campus=effective_frame.campus,
                limit=50,
            )

        async def _ft_call() -> tuple[list[EvidenceCandidate], str]:
            return await self._searcher.fulltext_query(
                query_text=rewritten_query,
                effective_date=as_of,
                topic_id=topic_id,
                audience=effective_frame.audience,
                grade=effective_frame.grade,
                campus=effective_frame.campus,
                limit=50,
            )

        vec_hits: list[EvidenceCandidate] = []
        ft_hits: list[EvidenceCandidate] = []
        current_snap: str | None = None
        if vec_exec and ft_exec:
            vec_res, ft_res = await asyncio.gather(_vec_call(), _ft_call(), return_exceptions=True)
            if isinstance(vec_res, asyncio.CancelledError) or isinstance(
                ft_res, asyncio.CancelledError
            ):
                raise asyncio.CancelledError()
            if isinstance(vec_res, BaseException) or isinstance(ft_res, BaseException):
                mb.set_stage("retrieve", "error", mb.ms_now(t_ret), "retrieve_sql_failed")
                mb.skip_remaining("retrieve", reason="upstream_stage_failed")
                if not is_rerank_arm:
                    mb.set_stage("rerank", "not_applicable", None, "arm_no_rerank")
                if not full_verify:
                    mb.set_stage("verify", "not_applicable", None, verify_na_reason)
                return self._failed_result(
                    group_code=work_code, mb=mb, error_code="RETRIEVE_UNAVAILABLE"
                )
            vec_hits, snap_v = vec_res
            ft_hits, snap_f = ft_res
            current_snap = snap_v or snap_f
        elif vec_exec:
            try:
                vec_hits, current_snap = await _vec_call()
            except Exception:
                mb.set_stage("retrieve", "error", mb.ms_now(t_ret), "retrieve_sql_failed")
                mb.skip_remaining("retrieve", reason="upstream_stage_failed")
                if not full_verify:
                    mb.set_stage("verify", "not_applicable", None, verify_na_reason)
                return self._failed_result(
                    group_code=work_code, mb=mb, error_code="RETRIEVE_UNAVAILABLE"
                )
        else:
            try:
                ft_hits, current_snap = await _ft_call()
            except Exception:
                mb.set_stage("retrieve", "error", mb.ms_now(t_ret), "retrieve_sql_failed")
                mb.skip_remaining("retrieve", reason="upstream_stage_failed")
                mb.set_stage("verify", "not_applicable", None, verify_na_reason)
                return self._failed_result(
                    group_code=work_code, mb=mb, error_code="RETRIEVE_UNAVAILABLE"
                )

        mb.retrieval["vectorCount"] = len(vec_hits) if vec_exec else None
        mb.retrieval["fulltextCount"] = len(ft_hits) if ft_exec else None
        mb.retrieval["embeddingSpaceMatched"] = True if vec_exec else None
        mb.corpus_drifted = (
            (current_snap != frozen_corpus_snap) if current_snap is not None else None
        )
        mb.corpus_drift_snapshot_id = current_snap if mb.corpus_drifted else None

        # 政策二次过滤
        policy_judge = BasicPolicyJudge()

        def _policy_ok(c: EvidenceCandidate) -> bool:
            return policy_judge.check_policy_conditions(
                meta={
                    "audiences": c.audiences,
                    "grades": c.grades,
                    "campuses": c.campuses,
                },
                frame=effective_frame,
                on_date=as_of,
            ).allowed

        route_snap: dict[int, Mapping[str, Any]] = {}
        rerank_scores: Mapping[int, float] | None = None
        rerank_ran = False

        custom_scheme_version = arm_spec.schema_version if arm_spec is not None else None
        snapshot_threshold: float | None = None
        if not is_custom and legacy_code in ("B", "C"):
            raw_pool = ft_hits if legacy_code == "B" else vec_hits
            pool = raw_pool[:20]
            policy_allowed_ids = {int(c.chunk_id) for c in raw_pool if _policy_ok(c)}
            policy_kept_ids = policy_allowed_ids
            mb.retrieval["policyExcludedCount"] = sum(
                1 for c in pool if int(c.chunk_id) not in policy_kept_ids
            )
            mb.retrieval["rrfTopCount"] = None
            selected = [c for c in pool if int(c.chunk_id) in policy_allowed_ids][: int(cfg.top_k)]
            mb.set_stage("rerank", "not_applicable", None, "arm_no_rerank")
        else:
            route_snap = dict(snapshot_route_hits(vec_hits, ft_hits))
            fused_raw = rrf_fuse(vec_hits, ft_hits, k=60, limit=20)
            fused_kept = [c for c in fused_raw if _policy_ok(c)]
            fused_kept_ids = {int(c.chunk_id) for c in fused_kept}
            policy_kept_ids = fused_kept_ids
            pool = list(fused_raw)
            mb.retrieval["rrfTopCount"] = len(fused_kept)
            mb.retrieval["policyExcludedCount"] = len(fused_raw) - len(fused_kept)
            no_rerank = (not is_custom and legacy_code == "D") or (
                is_custom and custom_engine == "disabled"
            )
            if no_rerank:
                selected = fused_kept[: int(cfg.top_k)]
                mb.set_stage("rerank", "not_applicable", None, "arm_no_rerank")
                if is_custom:
                    mb.rerank.update(
                        {
                            "engine": "disabled",
                            "schemeVersion": custom_scheme_version,
                            "bm25Alpha": None,
                        }
                    )
            else:
                t_rr = time.monotonic()
                rr_before = len(fused_kept)
                is_bm25 = is_custom and custom_engine == "bm25_rrf"
                trace_threshold = (
                    None
                    if is_bm25
                    else (
                        float(cfg.rerank_threshold)
                        if (is_custom or legacy_code in ("E", "F"))
                        else None
                    )
                )
                try:
                    if is_bm25:
                        rr = await apply_rerank(
                            rewritten_query,
                            fused_kept,
                            config=cfg,
                            reranker=self._reranker,
                            score_kind="bm25_rrf",
                            bm25_alpha=float(custom_alpha if custom_alpha is not None else 0.3),
                            score_threshold_version="bm25-rrf-v1",
                        )
                    else:
                        rr = await apply_experiment_rerank(
                            rewritten_query,
                            fused_kept,
                            top_k=int(cfg.top_k),
                            rerank_threshold=float(cfg.rerank_threshold),
                            reranker=self._reranker,
                        )
                except (RerankUnavailableError, RerankDegradedFailure, ValueError):
                    mb.set_stage("rerank", "error", mb.ms_now(t_rr), "rerank_service_unavailable")
                    mb.rerank.update(
                        {
                            "executed": True,
                            "threshold": trace_threshold,
                            "beforeCount": rr_before,
                            "keptCount": None,
                            "modelId": (
                                "bm25_rrf"
                                if is_bm25
                                else getattr(self._reranker, "model_id", "bge-reranker-v2-m3")
                            ),
                            "engine": custom_engine if is_custom else "bge_reranker_v2_m3",
                            "schemeVersion": custom_scheme_version,
                            "bm25Alpha": custom_alpha if is_bm25 else None,
                        }
                    )
                    mb.skip_remaining("rerank", reason="upstream_stage_failed")
                    if not full_verify:
                        mb.set_stage("verify", "not_applicable", None, verify_na_reason)
                    candidates_fail = build_candidates_snapshot(
                        arm_group_code=work_code,
                        pool=pool,
                        selected=[],
                        route_snap=route_snap,
                        policy_kept_ids=policy_kept_ids,
                        rerank_scores=None,
                        rank_kind=rank_kind,
                        rerank_threshold=trace_threshold,
                        rerank_ran=False,
                        rerank_engine=custom_engine if is_custom else None,
                        scheme_version=custom_scheme_version,
                        bm25_alpha=custom_alpha if is_bm25 else None,
                    )
                    return self._failed_result(
                        group_code=work_code,
                        mb=mb,
                        error_code="RERANK_UNAVAILABLE",
                        candidates=candidates_fail,
                    )
                rerank_ran = True
                rerank_scores = dict(rr.candidate_scores_all or rr.candidate_scores)
                selected = list(rr.candidates)
                snapshot_threshold = trace_threshold
                mb.set_stage("rerank", "completed", mb.ms_now(t_rr), None)
                mb.rerank.update(
                    {
                        "executed": True,
                        "threshold": trace_threshold,
                        "beforeCount": rr_before,
                        "keptCount": len(selected),
                        "modelId": (
                            rr.engine_used
                            if is_bm25
                            else getattr(self._reranker, "model_id", "bge-reranker-v2-m3")
                        ),
                        "engine": custom_engine if is_custom else "bge_reranker_v2_m3",
                        "schemeVersion": custom_scheme_version,
                        "bm25Alpha": custom_alpha if is_bm25 else None,
                    }
                )

        mb.set_stage("retrieve", "completed", mb.ms_now(t_ret), None)
        candidates_snap = build_candidates_snapshot(
            arm_group_code=work_code,
            pool=pool,
            selected=selected,
            route_snap=route_snap,
            policy_kept_ids=policy_kept_ids,
            rerank_scores=rerank_scores,
            rank_kind=rank_kind,
            rerank_threshold=snapshot_threshold,
            rerank_ran=rerank_ran,
            rerank_engine=(
                custom_engine
                if is_custom
                else ("bge_reranker_v2_m3" if legacy_code in ("E", "F") else None)
            ),
            scheme_version=custom_scheme_version,
            bm25_alpha=custom_alpha if (is_custom and custom_engine == "bm25_rrf") else None,
        )

        # 空入模证据：受控拒答（不调 LLM）
        if not selected:
            mb.set_stage("generate", "skipped", None, "no_selected_evidence")
            mb.set_stage("verify", "skipped", None, "no_selected_evidence")
            cs = mb.citations_dict(
                chain_mode=chain_mode,
                outcome_basis="empty_evidence_controlled_refusal",
                sentence_verification="not_run" if full_verify else "not_applied",
                citation_semantics="none",
                rank_kind=rank_kind,
                candidates=candidates_snap,
                citations=[],
            )
            return ArmRunResult(
                success=True,
                outcome="refused",
                visible_answer=NO_EVIDENCE_REPLY,
                error_code=None,
                citations_snapshot=cs,
                stage_metrics=mb.build_metrics(),
            )

        # 4. generate（+ F 句级校验）
        model_cfg = frozen.get("models", {}) if isinstance(frozen.get("models"), Mapping) else {}
        model_configured = bool(model_cfg.get("modelConfigured"))
        if not model_configured and self._router_factory is None:
            mb.set_stage("generate", "error", 0, "llm_not_configured")
            mb.set_stage("verify", "skipped", None, "upstream_stage_failed")
            if not full_verify:
                mb.set_stage("verify", "not_applicable", None, verify_na_reason)
            return self._failed_result(
                group_code=work_code,
                mb=mb,
                error_code="LLM_UNAVAILABLE",
                candidates=candidates_snap,
            )

        messages = build_prompt_messages(
            question=question,
            frame=effective_frame,
            evidence=selected,
            context_turns=context_window.turns,
        )
        router: Any = None
        try:
            if self._router_factory is not None:
                router = self._router_factory()
            else:
                route_cfg = build_primary_route_config(self._settings)
                from campusqa_shared.llm.llm_router import LlmRouter

                router = LlmRouter(
                    routes=[route_cfg],
                    connect_timeout=float(self._settings.llm_connect_timeout_seconds),
                    read_timeout=float(self._settings.llm_read_timeout_seconds),
                    max_retries=0,
                    retry_backoff=float(self._settings.llm_retry_backoff_seconds),
                    default_max_tokens=int(model_cfg.get("maxTokens") or 2048),
                    transport=self._llm_transport,
                )
        except (LlmError, ValueError, RuntimeError):
            mb.set_stage("generate", "error", 0, "llm_not_configured")
            mb.set_stage(
                "verify",
                "skipped" if full_verify else "not_applicable",
                None,
                "upstream_stage_failed",
            )
            return self._failed_result(
                group_code=work_code,
                mb=mb,
                error_code="LLM_UNAVAILABLE",
                candidates=candidates_snap,
            )

        buffer = SentenceBuffer()
        verifier = GroundingVerifier()
        raw_parts: list[str] = []
        verified_parts: list[str] = []
        ordered_chunks: list[EvidenceCandidate] = []
        chunk_rank_map: dict[int, int] = {}
        sent_unit_count = 0
        blocked_count = 0
        blocked_reasons: dict[str, int] = {}
        verify_elapsed = 0.0
        verify_ran = False
        local_cancelled = False
        finish_event: Any = None
        stream_error: Exception | None = None

        def _rank_of(evidence_idx: int) -> int:
            cand = selected[evidence_idx - 1]
            cid = int(cand.chunk_id)
            if cid not in chunk_rank_map:
                ordered_chunks.append(cand)
                chunk_rank_map[cid] = len(ordered_chunks)
            return chunk_rank_map[cid]

        t_gen = time.monotonic()
        try:
            async with aclosing(
                router.stream_events(
                    messages=messages,
                    temperature=float(cfg.temperature),
                    max_tokens=int(model_cfg.get("maxTokens") or 2048),
                    request_id=request_id,
                    read_timeout=float(self._settings.llm_read_timeout_seconds),
                    allow_failover=False,
                )
            ) as stream:
                while True:
                    next_task = asyncio.create_task(anext(stream))
                    cancel_task = asyncio.create_task(cancel_event.wait())
                    try:
                        done, _ = await asyncio.wait(
                            {next_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED
                        )
                    except BaseException:
                        next_task.cancel()
                        cancel_task.cancel()
                        raise
                    if cancel_task in done:
                        next_task.cancel()
                        await asyncio.gather(next_task, cancel_task, return_exceptions=True)
                        local_cancelled = True
                        break
                    cancel_task.cancel()
                    await asyncio.gather(cancel_task, return_exceptions=True)
                    try:
                        ev = next_task.result()
                    except StopAsyncIteration:
                        break
                    except Exception as exc:
                        stream_error = exc
                        break

                    if ev.type is LlmStreamEventType.FINISHED:
                        finish_event = ev
                        units = buffer.flush()
                    else:
                        if ev.delta and mb.first_raw_token_ms is None:
                            mb.first_raw_token_ms = mb.ms_now(t_gen)
                        units = buffer.feed(ev.delta)

                    if ev.model:
                        mb.model_actual = str(ev.model)
                    if units and mb.first_sentence_ms is None:
                        mb.first_sentence_ms = mb.ms_now(t_gen)

                    for unit in units:
                        if cancel_event.is_set():
                            local_cancelled = True
                            break
                        if full_verify:
                            verify_ran = True
                            tv0 = time.monotonic()
                            ver = verifier.verify_unit(unit, selected)
                            verify_elapsed += time.monotonic() - tv0
                            if not ver.ok:
                                blocked_count += 1
                                blocked_reasons[ver.reason] = blocked_reasons.get(ver.reason, 0) + 1
                                continue
                            final_sentence = relabel_sentence(unit, _rank_of)
                            if mb.first_token_ms is None:
                                mb.first_token_ms = mb.ms_now(t_gen)
                            verified_parts.append(final_sentence)
                            sent_unit_count += 1
                        else:
                            raw_parts.append(unit)
                    if local_cancelled:
                        break
                    if ev.type is LlmStreamEventType.FINISHED:
                        break
        finally:
            await _close_router_quiet(router)

        mb.set_stage("generate", "completed", mb.ms_now(t_gen), None)
        if local_cancelled:
            mb.set_stage("generate", "cancelled", mb.ms_now(t_gen), "turn_cancelled")
            mb.set_stage("verify", "cancelled" if verify_ran else "skipped", None, "turn_cancelled")
            return self._failed_result(
                group_code=work_code,
                mb=mb,
                error_code="UNAVAILABLE",
                visible_answer="".join(verified_parts) if full_verify else "".join(raw_parts),
                candidates=candidates_snap,
            )

        if stream_error is not None:
            err_code = (
                "LLM_UNAVAILABLE" if isinstance(stream_error, LlmError) else "LLM_UNAVAILABLE"
            )
            mb.set_stage("generate", "error", mb.ms_now(t_gen), "llm_stream_failed")
            mb.set_stage(
                "verify",
                "completed"
                if verify_ran
                else ("skipped" if full_verify else "not_applicable"),
                None,
                "upstream_stage_failed",
            )
            if isinstance(stream_error, LlmError) and getattr(stream_error, "attempts", None):
                mb.model_attempts = serialize_model_attempts(stream_error.attempts)
            return self._failed_result(
                group_code=work_code,
                mb=mb,
                error_code=err_code,
                visible_answer="".join(verified_parts) if full_verify else "".join(raw_parts),
                candidates=candidates_snap,
            )

        if finish_event is not None:
            usage_obj = getattr(finish_event, "usage", None)
            if usage_obj is not None:
                mb.usage = {
                    "promptTokens": usage_obj.prompt_tokens,
                    "completionTokens": usage_obj.completion_tokens,
                    "totalTokens": usage_obj.total_tokens,
                }
            attempts = getattr(finish_event, "attempts", ()) or ()
            mb.model_attempts = serialize_model_attempts(attempts)
            if not mb.model_actual:
                for att in reversed(mb.model_attempts):
                    if att.get("ok") and att.get("model"):
                        mb.model_actual = att.get("model")
                        mb.model_route_name = att.get("routeName")
                        break

        if not full_verify:
            raw_text = "".join(raw_parts)
            mb.set_stage("verify", "not_applicable", None, verify_na_reason)
            if not raw_text.strip():
                mb.set_stage("generate", "error", mb.ms_now(t_gen), "llm_empty_response")
                return self._failed_result(
                    group_code=work_code,
                    mb=mb,
                    error_code="LLM_UNAVAILABLE",
                    candidates=candidates_snap,
                )
            citations = build_baseline_citations(raw_text, selected)
            cs = mb.citations_dict(
                chain_mode=chain_mode,
                outcome_basis="model_completion_unverified",
                sentence_verification="not_applied",
                citation_semantics="model_labels_unverified",
                rank_kind=rank_kind,
                candidates=candidates_snap,
                citations=citations,
            )
            return ArmRunResult(
                success=True,
                outcome="answered",
                visible_answer=raw_text,
                error_code=None,
                citations_snapshot=cs,
                stage_metrics=mb.build_metrics(),
            )

        # F 完整校验链终态
        raw_seen_any = bool(
            finish_event is not None or sent_unit_count > 0 or blocked_count > 0 or verified_parts
        )
        if verify_ran or blocked_count > 0 or sent_unit_count > 0:
            mb.set_stage("verify", "completed", max(0, int(verify_elapsed * 1000)), None)
            mb.verify = {
                "executed": True,
                "passedCount": sent_unit_count,
                "blockedCount": blocked_count,
                "blockedReasons": blocked_reasons,
            }
        else:
            mb.set_stage("verify", "completed", 0, "no_sentence_output")
            mb.verify = {
                "executed": False,
                "passedCount": 0,
                "blockedCount": 0,
                "blockedReasons": {},
            }

        outcome_val = decide_final_outcome(
            emitted_sentence_count=sent_unit_count,
            used_citation_count=len(ordered_chunks),
            blocked_sentence_count=blocked_count,
        ).value
        visible_answer = "".join(verified_parts)
        if outcome_val in ("answered", "partial") and (
            not visible_answer.strip() or not ordered_chunks
        ):
            outcome_val = "refused"
        if outcome_val == "refused" and not visible_answer.strip():
            if not raw_seen_any:
                mb.set_stage("generate", "error", mb.ms_now(t_gen), "llm_empty_response")
                return self._failed_result(
                    group_code=work_code,
                    mb=mb,
                    error_code="LLM_UNAVAILABLE",
                    candidates=candidates_snap,
                )
            visible_answer = NO_EVIDENCE_REPLY

        if outcome_val in ("answered", "partial"):
            citations = [
                {
                    "rank": rank,
                    "chunkId": c.chunk_id,
                    "documentId": c.document_id,
                    "versionNo": c.version_no,
                    "score": c.rerank_score,
                    "verified": True,
                }
                for rank, c in enumerate(ordered_chunks, start=1)
            ]
            sem = "verified_used"
        else:
            citations = []
            sem = "none"

        cs = mb.citations_dict(
            chain_mode=chain_mode,
            outcome_basis="verified_full_chain",
            sentence_verification="applied",
            citation_semantics=sem,
            rank_kind=rank_kind,
            candidates=candidates_snap,
            citations=citations,
        )
        return ArmRunResult(
            success=True,
            outcome=outcome_val,
            visible_answer=visible_answer,
            error_code=None,
            citations_snapshot=cs,
            stage_metrics=mb.build_metrics(),
        )
