"""FR-A12 检索过程诊断响应 DTO：白名单字段、字符串 ID、未采集/未运行字段为 null。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import Schema

StageStatus = Literal["completed", "skipped", "degraded", "error", "cancelled", "unknown"]
TracePath = Literal["rag", "faq_direct", "scope_guard"]
TraceCompleteness = Literal["full", "partial", "minimal"]
CandidateSource = Literal["trace_snapshot", "citations_fallback", "none"]


class TraceStageOut(Schema):
    stage: str
    status: StageStatus
    ms: int | None = Field(default=None, ge=0)
    degraded: bool
    reason: str | None = None


class TraceContextOut(Schema):
    context_turns: int | None = Field(default=None, alias="contextTurns")
    used_turn_seqs: list[int] = Field(default_factory=list, alias="usedTurnSeqs")
    dropped_turn_seqs: list[int] = Field(default_factory=list, alias="droppedTurnSeqs")
    base_assistant_message_id: str | None = Field(default=None, alias="baseAssistantMessageId")


class TraceRetrievalOut(Schema):
    vector_count: int | None = Field(default=None, alias="vectorCount")
    fulltext_count: int | None = Field(default=None, alias="fulltextCount")
    vector_degraded: bool = Field(alias="vectorDegraded")
    fulltext_degraded: bool = Field(alias="fulltextDegraded")
    vector_error_category: str | None = Field(default=None, alias="vectorErrorCategory")
    fulltext_error_category: str | None = Field(default=None, alias="fulltextErrorCategory")
    embedding_model_id: str | None = Field(default=None, alias="embeddingModelId")
    rrf_top_count: int | None = Field(default=None, alias="rrfTopCount")
    rrf_k: int = Field(alias="rrfK")
    fusion_limit: int = Field(alias="fusionLimit")
    policy_excluded_count: int | None = Field(default=None, alias="policyExcludedCount")
    degraded: bool = Field(default=False)
    vector_expanded: bool = Field(default=False, alias="vectorExpanded")


class TraceRerankOut(Schema):
    rerank_enabled: bool | None = Field(default=None, alias="rerankEnabled")
    executed: bool
    skipped_by_config: bool = Field(alias="skippedByConfig")
    skipped_due_to_error: bool = Field(alias="skippedDueToError")
    degraded: bool
    score_source: str | None = Field(default=None, alias="scoreSource")
    rerank_threshold: float | None = Field(default=None, alias="rerankThreshold")
    top_k: int | None = Field(default=None, alias="topK")
    selected_count: int | None = Field(default=None, alias="selectedCount")
    reason: str | None = None
    rerank_model_id: str | None = Field(default=None, alias="rerankModelId")
    score_kind: str | None = Field(default=None, alias="scoreKind")
    score_threshold_applied: bool | None = Field(default=None, alias="scoreThresholdApplied")
    applied_score_threshold: float | None = Field(default=None, alias="appliedScoreThreshold")
    engine_attempted: str | None = Field(default=None, alias="engineAttempted")
    engine_used: str | None = Field(default=None, alias="engineUsed")
    bm25_alpha: float | None = Field(default=None, alias="bm25Alpha")
    degrade_reason: str | None = Field(default=None, alias="degradeReason")


class TraceCandidateOut(Schema):
    chunk_id: str | None = Field(default=None, alias="chunkId")
    document_id: str | None = Field(default=None, alias="documentId")
    doc_title: str | None = Field(default=None, alias="docTitle")
    vec_rank: int | None = Field(default=None, alias="vecRank")
    vec_score: float | None = Field(default=None, alias="vecScore")
    text_rank: int | None = Field(default=None, alias="textRank")
    text_score: float | None = Field(default=None, alias="textScore")
    rrf_score: float | None = Field(default=None, alias="rrfScore")
    rrf_rank: int | None = Field(default=None, alias="rrfRank")
    rerank_score: float | None = Field(default=None, alias="rerankScore")
    rerank_rank: int | None = Field(default=None, alias="rerankRank")
    kept: bool
    cited: bool
    citation_ids: list[str] = Field(default_factory=list, alias="citationIds")
    citation_ranks: list[int] = Field(default_factory=list, alias="citationRanks")
    fusion_kept: bool = Field(alias="fusionKept")
    policy_excluded: bool = Field(alias="policyExcluded")
    drop_reason: str | None = Field(default=None, alias="dropReason")
    rerank_logit: float | None = Field(default=None, alias="rerankLogit")
    rerank_passed: bool | None = Field(default=None, alias="rerankPassed")


class TraceCitationOut(Schema):
    id: str
    chunk_id: str | None = Field(default=None, alias="chunkId")
    document_id: str = Field(alias="documentId")
    version_no: int = Field(alias="versionNo")
    doc_title: str = Field(alias="docTitle")
    section_title: str | None = Field(default=None, alias="sectionTitle")
    page_start: int | None = Field(default=None, alias="pageStart")
    page_end: int | None = Field(default=None, alias="pageEnd")
    rank: int
    score: float | None = None


class TraceVerifyOut(Schema):
    passed_count: int | None = Field(default=None, alias="passedCount")
    blocked_count: int | None = Field(default=None, alias="blockedCount")
    blocked_reasons: dict[str, int] = Field(default_factory=dict, alias="blockedReasons")


class TraceModelAttemptOut(Schema):
    route_name: str | None = Field(default=None, alias="routeName")
    model: str | None = None
    ok: bool
    category: str | None = None
    status: int | None = None
    latency_ms: int | None = Field(default=None, alias="latencyMs")
    prompt_tokens: int | None = Field(default=None, alias="promptTokens")
    completion_tokens: int | None = Field(default=None, alias="completionTokens")
    total_tokens: int | None = Field(default=None, alias="totalTokens")
    selected: bool


class TraceUsageOut(Schema):
    prompt_tokens: int | None = Field(default=None, alias="promptTokens")
    completion_tokens: int | None = Field(default=None, alias="completionTokens")
    total_tokens: int | None = Field(default=None, alias="totalTokens")


class TraceOut(Schema):
    message_id: str = Field(alias="messageId")
    question_id: str = Field(alias="questionId")
    session_id: str = Field(alias="sessionId")
    status: str
    outcome: str | None = None
    error_code: str | None = Field(default=None, alias="errorCode")
    cancel_reason: str | None = Field(default=None, alias="cancelReason")
    session_deleted: bool = Field(alias="sessionDeleted")
    faq_id: str | None = Field(default=None, alias="faqId")
    path: TracePath
    completeness: TraceCompleteness
    candidate_source: CandidateSource = Field(alias="candidateSource")
    message_created_at: datetime = Field(alias="messageCreatedAt")
    finished_at: datetime | None = Field(default=None, alias="finishedAt")
    generated_at: datetime = Field(alias="generatedAt")
    rewritten_query: str | None = Field(default=None, alias="rewrittenQuery")
    context: TraceContextOut
    config_version_no: int | None = Field(default=None, alias="configVersionNo")
    config_source: str | None = Field(default=None, alias="configSource")
    config_snapshot: dict[str, int | float | bool] | None = Field(
        default=None, alias="configSnapshot"
    )
    clarify_rule_version: str | None = Field(default=None, alias="clarifyRuleVersion")
    frame_effective: dict[str, object] | None = Field(default=None, alias="frameEffective")
    stages: list[TraceStageOut]
    retrieval: TraceRetrievalOut
    rerank: TraceRerankOut
    candidates: list[TraceCandidateOut]
    citations: list[TraceCitationOut]
    citation_ids: list[str] = Field(alias="citationIds")
    unmatched_citation_count: int = Field(alias="unmatchedCitationCount")
    verify: TraceVerifyOut
    model: str | None = None
    model_route_name: str | None = Field(default=None, alias="modelRouteName")
    model_attempts: list[TraceModelAttemptOut] = Field(alias="modelAttempts")
    latency_ms: int | None = Field(default=None, alias="latencyMs")
    first_token_ms: int | None = Field(default=None, alias="firstTokenMs")
    first_raw_token_ms: int | None = Field(default=None, alias="firstRawTokenMs")
    token_count: int | None = Field(default=None, alias="tokenCount")
    usage: TraceUsageOut
