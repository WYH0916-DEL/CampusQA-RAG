"""FR-A13 对照实验台请求与响应 DTO（camelCase、字符串 ID、白名单模型）。"""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field, StrictInt, field_validator, model_validator

from app.modules.experiments.validation import (
    ensure_clean_string,
    positive_id_value,
    validate_as_of,
    validate_custom_arm_key,
    validate_custom_arm_label,
    validate_custom_rerun_subset,
    validate_groups,
    validate_question_text,
    validate_rerun_groups,
    validate_rerun_groups_loose,
    validate_snapshot_id,
)
from app.schemas.common import Schema

RunKind = Literal["sandbox", "offline"]
RunStatus = Literal["queued", "running", "succeeded", "partial_failed", "failed", "cancelled"]
ItemStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
Verdict = Literal["correct", "partial", "incorrect", "ungrounded"]
OutcomeCode = Literal["answered", "partial", "clarify", "refused", "unsupported"]
RankKind = Literal["fusion_rrf", "single_fulltext", "single_vector", "not_applicable"]
StageStatus = Literal["completed", "skipped", "not_applicable", "error", "cancelled", "unknown"]
ChainMode = Literal["verified_full", "baseline_unverified", "archived_offline", "not_run"]
SentenceVerification = Literal["applied", "not_applied", "not_run", "unknown"]
CitationSemantics = Literal["verified_used", "model_labels_unverified", "archived_snapshot", "none"]
CustomRerankEngine = Literal["disabled", "bge_reranker_v2_m3", "bm25_rrf"]
RunMode = Literal["legacy", "custom"]


class CustomArmScheme(Schema):
    retrieval: Literal["rrf"] = "rrf"
    rerank_engine: CustomRerankEngine = Field(alias="rerankEngine")
    bm25_alpha: float | None = Field(default=None, alias="bm25Alpha")
    top_k: int = Field(default=5, alias="topK")

    @field_validator("top_k", mode="before")
    @classmethod
    def check_top_k(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("topK 必须为整数")
        if not 1 <= value <= 20:
            raise ValueError("topK 取值范围须为 1～20")
        return value

    @field_validator("bm25_alpha", mode="before")
    @classmethod
    def check_bm25_alpha(cls, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("bm25Alpha 必须为 [0,1] 内有限数值")
        number = float(value)
        if not math.isfinite(number) or not 0.0 <= number <= 1.0:
            raise ValueError("bm25Alpha 必须为 [0,1] 内有限数值")
        return number

    @model_validator(mode="after")
    def normalize_engine_fields(self) -> CustomArmScheme:
        if self.rerank_engine == "bm25_rrf":
            if self.bm25_alpha is None:
                self.bm25_alpha = 0.3
        elif self.bm25_alpha is not None:
            raise ValueError("bm25Alpha 仅适用于 bm25_rrf")
        return self

    def normalized(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "retrieval": self.retrieval,
            "rerankEngine": self.rerank_engine,
            "topK": self.top_k,
        }
        if self.rerank_engine == "bm25_rrf":
            data["bm25Alpha"] = float(self.bm25_alpha if self.bm25_alpha is not None else 0.3)
        return data


class CustomArmRequest(Schema):
    arm_key: str = Field(alias="armKey")
    label: str
    scheme: CustomArmScheme

    @field_validator("arm_key", mode="before")
    @classmethod
    def check_arm_key(cls, value: Any) -> str:
        return validate_custom_arm_key(value)

    @field_validator("label", mode="before")
    @classmethod
    def check_label(cls, value: Any) -> str:
        return validate_custom_arm_label(value)

    def normalized(self) -> dict[str, Any]:
        return {
            "armKey": self.arm_key,
            "label": self.label,
            "scheme": self.scheme.normalized(),
        }


class CustomArmOut(Schema):
    arm_key: str = Field(alias="armKey")
    label: str
    scheme: CustomArmScheme
    enabled: bool = True
    unavailable_reason: str | None = Field(default=None, alias="unavailableReason")


class OfflineReferenceOut(Schema):
    arm_key: str = Field(alias="armKey")
    label: str
    source: str
    online: bool
    metric_basis: str = Field(alias="metricBasis")
    note: str


class ExperimentCreateRequest(Schema):
    question: str
    groups: list[str] | None = None
    custom_arms: list[CustomArmRequest] | None = Field(default=None, alias="customArms")
    as_of: date = Field(alias="asOf")
    snapshot_id: str = Field(alias="snapshotId")
    parent_run_id: str | None = Field(default=None, alias="parentRunId")
    rerun_groups: list[str] | None = Field(default=None, alias="rerunGroups")

    @field_validator("question", mode="before")
    @classmethod
    def check_question(cls, value: Any) -> str:
        return validate_question_text(value)

    @field_validator("groups", mode="before")
    @classmethod
    def check_groups(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return validate_groups(value)

    @field_validator("custom_arms", mode="before")
    @classmethod
    def check_custom_arms_shape(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, list):
            raise ValueError("customArms 必须为数组")
        return value

    @field_validator("as_of", mode="before")
    @classmethod
    def check_as_of(cls, value: Any) -> date:
        return validate_as_of(value)

    @field_validator("snapshot_id", mode="before")
    @classmethod
    def check_snapshot_id(cls, value: Any) -> str:
        return validate_snapshot_id(value)

    @field_validator("parent_run_id", mode="before")
    @classmethod
    def check_parent_run_id(cls, value: Any) -> str | None:
        if value is None:
            return None
        positive_id_value(value)
        return str(value)

    @field_validator("rerun_groups", mode="before")
    @classmethod
    def check_rerun_groups(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        return validate_rerun_groups_loose(value)

    @model_validator(mode="after")
    def check_mode_and_parent_rerun_pair(self) -> ExperimentCreateRequest:
        if self.groups is None and self.custom_arms is None:
            raise ValueError("groups 与 customArms 至少提供一个")
        if self.groups is not None and self.custom_arms is not None:
            raise ValueError("groups 与 customArms 互斥，只能二选一")
        if self.custom_arms is not None:
            if not 2 <= len(self.custom_arms) <= 6:
                raise ValueError("customArms 至少 2 个且最多 6 个")
            keys = [arm.arm_key for arm in self.custom_arms]
            if len(set(keys)) != len(keys):
                raise ValueError("customArms 的 armKey 不可重复")
            self.custom_arms = sorted(self.custom_arms, key=lambda arm: arm.arm_key)
            validate_custom_rerun_subset(self.rerun_groups, set(keys))
        elif self.rerun_groups is not None:
            self.rerun_groups = validate_rerun_groups(self.rerun_groups)
        if self.parent_run_id is None and self.rerun_groups is not None:
            raise ValueError("rerunGroups 仅随 parentRunId 一起使用")
        return self

    @property
    def mode(self) -> RunMode:
        return "custom" if self.custom_arms is not None else "legacy"

    def normalized_custom_arms(self) -> list[dict[str, Any]] | None:
        if self.custom_arms is None:
            return None
        return [arm.normalized() for arm in self.custom_arms]


class CancelRequest(Schema):
    pass


class RatingScoresInput(Schema):
    required_points_total: StrictInt | None = Field(
        default=None, ge=0, le=10000, alias="requiredPointsTotal"
    )
    required_points_hit: StrictInt | None = Field(
        default=None, ge=0, le=10000, alias="requiredPointsHit"
    )
    citation_pairs_total: StrictInt | None = Field(
        default=None, ge=0, le=10000, alias="citationPairsTotal"
    )
    citation_pairs_correct: StrictInt | None = Field(
        default=None, ge=0, le=10000, alias="citationPairsCorrect"
    )

    @model_validator(mode="after")
    def check_score_relations(self) -> RatingScoresInput:
        if self.required_points_hit is not None and (
            self.required_points_total is None
            or self.required_points_hit > self.required_points_total
        ):
            raise ValueError("requiredPointsHit 须非空且不大于 requiredPointsTotal")
        if self.citation_pairs_correct is not None and (
            self.citation_pairs_total is None
            or self.citation_pairs_correct > self.citation_pairs_total
        ):
            raise ValueError("citationPairsCorrect 须非空且不大于 citationPairsTotal")
        return self

    def normalized(self) -> dict[str, int] | None:
        data = self.model_dump(exclude_none=True, by_alias=True)
        return data or None


class RatingCreateRequest(Schema):
    item_id: str = Field(alias="itemId")
    verdict: Verdict
    reason: str
    scores: RatingScoresInput | None = None

    @field_validator("item_id", mode="before")
    @classmethod
    def check_item_id(cls, value: Any) -> str:
        positive_id_value(value)
        return str(value)

    @field_validator("reason", mode="before")
    @classmethod
    def check_reason(cls, value: Any) -> str:
        cleaned = ensure_clean_string(value).strip()
        if not 1 <= len(cleaned) <= 1000:
            raise ValueError("reason 去空白后长度须为 1～1000 字")
        return cleaned

    def normalized_scores(self) -> dict[str, int] | None:
        return self.scores.normalized() if self.scores is not None else None


class CurrentSnapshotOut(Schema):
    snapshot_id: str = Field(alias="snapshotId")
    as_of: date = Field(alias="asOf")
    document_count: int = Field(ge=0, alias="documentCount")
    chunk_count: int = Field(ge=0, alias="chunkCount")
    ready: bool


class ExperimentRuntimeDefaultsOut(Schema):
    model_id: str | None = Field(alias="modelId")
    model_configured: bool = Field(alias="modelConfigured")
    max_tokens: int = Field(gt=0, alias="maxTokens")
    input_token_budget_per_call: int = Field(gt=0, alias="inputTokenBudgetPerCall")
    config_version_no: int | None = Field(alias="configVersionNo")
    config_snapshot: dict[str, int | float | bool] | None = Field(alias="configSnapshot")
    input_price_per_million_tokens: float | None = Field(alias="inputPricePerMillionTokens")
    output_price_per_million_tokens: float | None = Field(alias="outputPricePerMillionTokens")
    price_date: str | None = Field(alias="priceDate")
    currency: str
    prices_configured: bool = Field(alias="pricesConfigured")


class ExperimentSummaryOut(Schema):
    run_id: str = Field(alias="runId")
    question: str
    kind: RunKind
    status: RunStatus
    mode: RunMode = "legacy"
    custom_arms: list[CustomArmOut] | None = Field(default=None, alias="customArms")
    offline_references: list[OfflineReferenceOut] | None = Field(
        default=None, alias="offlineReferences"
    )
    groups: list[str]
    group_count: int = Field(ge=0, alias="groupCount")
    blind: bool
    group_masked: bool = Field(alias="groupMasked")
    unlocked_at: datetime | None = Field(alias="unlockedAt")
    parent_run_id: str | None = Field(alias="parentRunId")
    estimated_calls: int = Field(alias="estimatedCalls")
    revision: int = Field(ge=1)
    item_count: int = Field(ge=0, alias="itemCount")
    succeeded_item_count: int = Field(ge=0, alias="succeededItemCount")
    failed_item_count: int = Field(ge=0, alias="failedItemCount")
    cancelled_item_count: int = Field(ge=0, alias="cancelledItemCount")
    progress: int = Field(ge=0, le=100)
    created_by: str = Field(alias="createdBy")
    created_by_name: str = Field(alias="createdByName")
    created_at: datetime = Field(alias="createdAt")
    started_at: datetime | None = Field(alias="startedAt")
    finished_at: datetime | None = Field(alias="finishedAt")
    updated_at: datetime = Field(alias="updatedAt")
    note: str


class ExperimentListOut(Schema):
    items: list[ExperimentSummaryOut]
    page: int = Field(ge=1)
    page_size: int = Field(ge=1, le=100, alias="pageSize")
    total: int = Field(ge=0)
    current_snapshot: CurrentSnapshotOut = Field(alias="currentSnapshot")
    runtime_defaults: ExperimentRuntimeDefaultsOut = Field(alias="runtimeDefaults")


class ExperimentAcceptedOut(Schema):
    run_id: str = Field(alias="runId")
    status: RunStatus
    kind: RunKind
    mode: RunMode = "legacy"
    custom_arms: list[CustomArmOut] | None = Field(default=None, alias="customArms")
    groups: list[str]
    target_groups: list[str] = Field(alias="targetGroups")
    estimated_calls: int = Field(alias="estimatedCalls")
    config_version_no: int = Field(ge=1, alias="configVersionNo")
    snapshot_id: str = Field(alias="snapshotId")
    parent_run_id: str | None = Field(alias="parentRunId")
    replayed: bool
    created_at: datetime = Field(alias="createdAt")


class ExperimentCancelOut(Schema):
    run_id: str = Field(alias="runId")
    status: RunStatus
    previous_status: RunStatus = Field(alias="previousStatus")
    cancelled_count: int = Field(ge=0, alias="cancelledCount")
    total_cancelled_count: int = Field(ge=0, alias="totalCancelledCount")
    succeeded_count: int = Field(ge=0, alias="succeededCount")
    failed_count: int = Field(ge=0, alias="failedCount")
    changed: bool
    revision: int = Field(ge=1)
    finished_at: datetime | None = Field(alias="finishedAt")
    updated_at: datetime = Field(alias="updatedAt")


class RatingScoresOut(Schema):
    required_points_total: int | None = Field(default=None, alias="requiredPointsTotal")
    required_points_hit: int | None = Field(default=None, alias="requiredPointsHit")
    citation_pairs_total: int | None = Field(default=None, alias="citationPairsTotal")
    citation_pairs_correct: int | None = Field(default=None, alias="citationPairsCorrect")


class RatingOut(Schema):
    id: str
    item_id: str = Field(alias="itemId")
    reviewer_id: str = Field(alias="reviewerId")
    verdict: Verdict
    reason: str
    scores: RatingScoresOut | None = None
    revision: int = Field(ge=1)
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class CorpusDocumentPublicOut(Schema):
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    file_hash: str = Field(alias="fileHash")
    chunk_count: int = Field(ge=0, alias="chunkCount")
    embedding_models: list[str] = Field(alias="embeddingModels")


class CorpusPublicOut(Schema):
    snapshot_id: str = Field(alias="snapshotId")
    index_version: str = Field(alias="indexVersion")
    embedding_model_id: str | None = Field(alias="embeddingModelId")
    embedding_dimension: int = Field(gt=0, alias="embeddingDimension")
    embedding_models: list[str] = Field(alias="embeddingModels")
    embedding_space_matched: bool | None = Field(alias="embeddingSpaceMatched")
    document_count: int = Field(ge=0, alias="documentCount")
    chunk_count: int = Field(ge=0, alias="chunkCount")
    documents: list[CorpusDocumentPublicOut]


class ModelsPublicOut(Schema):
    provider: str
    model_id: str | None = Field(alias="modelId")
    model_configured: bool = Field(alias="modelConfigured")
    max_tokens: int = Field(gt=0, alias="maxTokens")
    allow_failover: bool = Field(alias="allowFailover")


class FixedTurnPublicOut(Schema):
    user_seq: int = Field(alias="userSeq")
    question: str
    answer: str
    outcome: str | None


class BaseFramePublicOut(Schema):
    audience: str | None = None
    grade: int | None = None
    campus: str | None = None
    matter: str | None = None


class ContextPublicOut(Schema):
    identity_mode: str = Field(alias="identityMode")
    topic_id: str | None = Field(alias="topicId")
    context_turns: int = Field(alias="contextTurns")
    fixed_turns: list[FixedTurnPublicOut] = Field(alias="fixedTurns")
    base_frame: BaseFramePublicOut = Field(alias="baseFrame")


class BudgetPublicOut(Schema):
    estimated_calls: int = Field(ge=0, alias="estimatedCalls")
    max_llm_calls: int = Field(ge=0, alias="maxLlmCalls")
    max_batch_calls: int = Field(ge=0, alias="maxBatchCalls")
    input_token_budget_per_call: int = Field(ge=0, alias="inputTokenBudgetPerCall")
    max_tokens_per_call: int = Field(ge=0, alias="maxTokensPerCall")
    input_price_per_million_tokens: float | None = Field(alias="inputPricePerMillionTokens")
    output_price_per_million_tokens: float | None = Field(alias="outputPricePerMillionTokens")
    currency: str
    price_date: str | None = Field(alias="priceDate")
    prices_configured: bool = Field(alias="pricesConfigured")
    max_estimated_cost: float | None = Field(alias="maxEstimatedCost")


class ArmParamsPublicOut(Schema):
    evidence_top_k: int = Field(alias="evidenceTopK")
    similarity_threshold: float | None = Field(alias="similarityThreshold")
    rerank_threshold: float | None = Field(alias="rerankThreshold")
    rerank_executed: bool = Field(alias="rerankExecuted")
    vector_candidate_limit: int | None = Field(alias="vectorCandidateLimit")
    fulltext_candidate_limit: int | None = Field(alias="fulltextCandidateLimit")
    rrf_k: int | None = Field(alias="rrfK")
    fusion_limit: int | None = Field(alias="fusionLimit")
    verify_sentences: bool = Field(alias="verifySentences")
    refusal_policy: str = Field(alias="refusalPolicy")
    faq_shortcut_enabled: bool = Field(alias="faqShortcutEnabled")
    recommendation_enabled: bool = Field(alias="recommendationEnabled")
    shared_cache_enabled: bool = Field(alias="sharedCacheEnabled")


class ArmParamsPublicItemOut(Schema):
    group_code: str | None = Field(alias="groupCode")
    group_label: str = Field(alias="groupLabel")
    params: ArmParamsPublicOut


class FrozenSpecPublicOut(Schema):
    schema_version: int = Field(alias="schemaVersion")
    mode: RunMode = "legacy"
    custom_schema_version: str | None = Field(default=None, alias="customSchemaVersion")
    custom_arms: list[CustomArmOut] = Field(default_factory=list, alias="customArms")
    blind: bool
    as_of: date = Field(alias="asOf")
    snapshot_id: str = Field(alias="snapshotId")
    config_version_no: int = Field(alias="configVersionNo")
    config_snapshot: dict[str, int | float | bool] = Field(alias="configSnapshot")
    config_source: str = Field(alias="configSource")
    clarify_rule_version: str = Field(alias="clarifyRuleVersion")
    prompt_version: str = Field(alias="promptVersion")
    corpus: CorpusPublicOut
    models: ModelsPublicOut
    context: ContextPublicOut
    budget: BudgetPublicOut
    arms: list[ArmParamsPublicItemOut]


class CandidateEvidenceOut(Schema):
    chunk_id: str = Field(alias="chunkId")
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    doc_title: str = Field(alias="docTitle")
    section_title: str | None = Field(alias="sectionTitle")
    page_no: int | None = Field(alias="pageNo")
    page_end: int | None = Field(alias="pageEnd")
    content: str
    excerpt: str
    rank: int
    rank_kind: RankKind = Field(alias="rankKind")
    vec_rank: int | None = Field(alias="vecRank")
    vec_score: float | None = Field(alias="vecScore")
    text_rank: int | None = Field(alias="textRank")
    text_score: float | None = Field(alias="textScore")
    rrf_score: float | None = Field(alias="rrfScore")
    rerank_score: float | None = Field(alias="rerankScore")
    policy_excluded: bool = Field(alias="policyExcluded")
    kept: bool
    input_rank: int | None = Field(alias="inputRank")
    drop_reason: str | None = Field(alias="dropReason")
    rerank_engine: str | None = Field(default=None, alias="rerankEngine")
    scheme_version: str | None = Field(default=None, alias="schemeVersion")
    bm25_alpha: float | None = Field(default=None, alias="bm25Alpha")


class CitationRefOut(Schema):
    rank: int
    chunk_id: str = Field(alias="chunkId")
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    score: float | None = None
    verified: bool


class CitationsSnapshotOut(Schema):
    chain_mode: ChainMode = Field(alias="chainMode")
    outcome_basis: str | None = Field(alias="outcomeBasis")
    sentence_verification: SentenceVerification = Field(alias="sentenceVerification")
    citation_semantics: CitationSemantics = Field(alias="citationSemantics")
    evidence_applicable: bool = Field(alias="evidenceApplicable")
    rank_kind: RankKind = Field(alias="rankKind")
    candidates: list[CandidateEvidenceOut]
    citations: list[CitationRefOut]


class StageTimingOut(Schema):
    stage: str
    status: StageStatus
    ms: int | None = None
    reason: str | None = None


class RetrievalMetricsOut(Schema):
    vector_executed: bool = Field(alias="vectorExecuted")
    fulltext_executed: bool = Field(alias="fulltextExecuted")
    vector_count: int | None = Field(alias="vectorCount")
    fulltext_count: int | None = Field(alias="fulltextCount")
    rrf_top_count: int | None = Field(alias="rrfTopCount")
    policy_excluded_count: int | None = Field(alias="policyExcludedCount")
    embedding_model_id: str | None = Field(alias="embeddingModelId")
    embedding_space_matched: bool | None = Field(alias="embeddingSpaceMatched")


class RerankMetricsOut(Schema):
    executed: bool
    threshold: float | None
    before_count: int | None = Field(alias="beforeCount")
    kept_count: int | None = Field(alias="keptCount")
    model_id: str | None = Field(alias="modelId")
    engine: str | None = None
    scheme_version: str | None = Field(default=None, alias="schemeVersion")
    bm25_alpha: float | None = Field(default=None, alias="bm25Alpha")


class VerifyMetricsOut(Schema):
    executed: bool
    passed_count: int | None = Field(alias="passedCount")
    blocked_count: int | None = Field(alias="blockedCount")
    blocked_reasons: dict[str, int] = Field(alias="blockedReasons")


class TokenUsageOut(Schema):
    prompt_tokens: int | None = Field(alias="promptTokens")
    completion_tokens: int | None = Field(alias="completionTokens")
    total_tokens: int | None = Field(alias="totalTokens")


class CostOut(Schema):
    currency: str
    amount: float | None
    input_unit_price: float | None = Field(alias="inputUnitPrice")
    output_unit_price: float | None = Field(alias="outputUnitPrice")
    price_date: str | None = Field(alias="priceDate")


class ModelAttemptOut(Schema):
    route_name: str | None = Field(alias="routeName")
    model: str | None = None
    ok: bool
    category: str | None = None
    status: int | None = None
    latency_ms: int | None = Field(alias="latencyMs")
    prompt_tokens: int | None = Field(alias="promptTokens")
    completion_tokens: int | None = Field(alias="completionTokens")
    total_tokens: int | None = Field(alias="totalTokens")
    selected: bool


class FrameSummaryOut(Schema):
    topic_id: str | None = Field(alias="topicId")
    audience: str | None = None
    grade: int | None = None
    campus: str | None = None
    matter: str | None = None
    as_of: str | None = Field(alias="asOf")


class StageMetricsOut(Schema):
    stages: list[StageTimingOut]
    retrieval: RetrievalMetricsOut
    rerank: RerankMetricsOut
    verify: VerifyMetricsOut
    latency_ms: int | None = Field(alias="latencyMs")
    first_token_ms: int | None = Field(alias="firstTokenMs")
    first_sentence_ms: int | None = Field(alias="firstSentenceMs")
    first_raw_token_ms: int | None = Field(alias="firstRawTokenMs")
    usage: TokenUsageOut
    cost: CostOut
    model_requested: str | None = Field(alias="modelRequested")
    model_actual: str | None = Field(alias="modelActual")
    model_route_name: str | None = Field(alias="modelRouteName")
    model_attempts: list[ModelAttemptOut] = Field(alias="modelAttempts")
    frame_effective: FrameSummaryOut = Field(alias="frameEffective")
    clarify_rule_version: str | None = Field(alias="clarifyRuleVersion")
    corpus_drifted: bool | None = Field(alias="corpusDrifted")
    corpus_drift_snapshot_id: str | None = Field(alias="corpusDriftSnapshotId")
    error_message: str | None = Field(alias="errorMessage")


class ExperimentItemOut(Schema):
    item_id: str = Field(alias="itemId")
    run_id: str = Field(alias="runId")
    group_code: str | None = Field(alias="groupCode")
    arm_alias: str = Field(alias="armAlias")
    group_label: str = Field(alias="groupLabel")
    status: ItemStatus
    outcome: OutcomeCode | None = None
    visible_answer: str = Field(alias="visibleAnswer")
    citations_snapshot: CitationsSnapshotOut = Field(alias="citationsSnapshot")
    stage_metrics: StageMetricsOut = Field(alias="stageMetrics")
    error_code: str | None = Field(alias="errorCode")
    final_verdict: Verdict | None = Field(alias="finalVerdict")
    my_rating: RatingOut | None = Field(alias="myRating")
    ratings: list[RatingOut]
    rating_count: int = Field(ge=0, alias="ratingCount")
    needs_arbitration: bool = Field(alias="needsArbitration")
    revision: int = Field(ge=1)
    started_at: datetime | None = Field(alias="startedAt")
    finished_at: datetime | None = Field(alias="finishedAt")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class RerunInfoOut(Schema):
    parent_run_id: str = Field(alias="parentRunId")
    target_groups: list[str] = Field(alias="targetGroups")


class ExperimentDetailOut(ExperimentSummaryOut):
    frozen_spec: FrozenSpecPublicOut = Field(alias="frozenSpec")
    rerun_info: RerunInfoOut | None = Field(alias="rerunInfo")
    corpus_drifted: bool | None = Field(alias="corpusDrifted")
    items: list[ExperimentItemOut]
    notice: str
    blind_notice: str | None = Field(alias="blindNotice")
