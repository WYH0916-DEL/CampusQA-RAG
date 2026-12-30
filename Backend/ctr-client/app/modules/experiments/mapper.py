"""实验只读白名单投影与快照哈希/匿名别名纯函数（零 SQLAlchemy/asyncpg 依赖）。"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from collections.abc import Mapping, Sequence
from typing import Any

from campusqa_shared.rag.config import RagConfig

from app.modules.experiments.constants import (
    ALIAS_POOL,
    ALL_GROUP_ORDER,
    ARM_LABELS,
    BLIND_NOTICE,
    DETAIL_NOTICE,
    NOTE_MASKED,
    NOTE_OFFLINE,
    NOTE_SANDBOX,
    OFFLINE_REFERENCES,
    STAGE_ORDER,
    TERMINAL_RUN_STATUSES,
    VERDICTS,
)
from app.modules.experiments.schemas import (
    ArmParamsPublicItemOut,
    ArmParamsPublicOut,
    BaseFramePublicOut,
    BudgetPublicOut,
    CandidateEvidenceOut,
    CitationRefOut,
    CitationsSnapshotOut,
    ContextPublicOut,
    CorpusDocumentPublicOut,
    CorpusPublicOut,
    CostOut,
    CustomArmOut,
    CustomArmScheme,
    ExperimentItemOut,
    ExperimentSummaryOut,
    FixedTurnPublicOut,
    FrameSummaryOut,
    FrozenSpecPublicOut,
    ModelAttemptOut,
    ModelsPublicOut,
    OfflineReferenceOut,
    RatingOut,
    RatingScoresOut,
    RerankMetricsOut,
    RerunInfoOut,
    RetrievalMetricsOut,
    StageMetricsOut,
    StageTimingOut,
    TokenUsageOut,
    VerifyMetricsOut,
)

_STAGE_STATUSES = {"completed", "skipped", "not_applicable", "error", "cancelled", "unknown"}
_RANK_KINDS = {"fusion_rrf", "single_fulltext", "single_vector", "not_applicable"}
_CHAIN_MODES = {"verified_full", "baseline_unverified", "archived_offline", "not_run"}
_SENTENCE_VERIF = {"applied", "not_applied", "not_run", "unknown"}
_CITATION_SEMANTICS = {"verified_used", "model_labels_unverified", "archived_snapshot", "none"}
_OUTCOME_BASES = {
    "verified_full_chain",
    "model_completion_unverified",
    "empty_evidence_controlled_refusal",
    "scope_guard",
    "archived_offline",
}
_DROP_REASONS = {
    "rerank_threshold_cutoff",
    "topk_cutoff",
    "policy_filter",
    "not_applicable",
}
_OUTCOMES = {"answered", "partial", "clarify", "refused", "unsupported"}

_REASON_RE = re.compile(r"^[a-z0-9_]{1,60}$")
_REASON_KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")
_CS_SNAP_RE = re.compile(r"^csnap_[0-9a-f]{64}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ERR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _opt_int(value: Any, *, minimum: int = 0) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return int(value) if value >= minimum else None


def _pos_int(value: Any) -> int | None:
    return _opt_int(value, minimum=1)


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _nonneg_float(value: Any) -> float | None:
    result = _finite_float(value)
    return result if result is not None and result >= 0 else None


def _ratio_float(value: Any) -> float | None:
    result = _finite_float(value)
    return result if result is not None and 0.0 <= result <= 1.0 else None


def _clean_text(value: Any, max_len: int, *, allow_newline: bool = False) -> str:
    if not isinstance(value, str):
        return ""
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if code < 32 and not (allow_newline and ch in ("\n", "\t")):
            continue
        if code == 127:
            continue
        out.append(ch)
        if len(out) >= max_len:
            break
    return "".join(out)


def _opt_text(value: Any, max_len: int) -> str | None:
    cleaned = _clean_text(value, max_len).strip()
    return cleaned or None


def _pos_id_str(value: Any) -> str | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return str(int(value))
    if isinstance(value, str) and value.isdigit():
        num = int(value)
        if num > 0 and 0 < num <= 2**63 - 1:
            return str(num)
    return None


def _custom_mode(frozen: Mapping[str, Any]) -> bool:
    return frozen.get("mode") == "custom" and isinstance(frozen.get("customArms"), list)


def _custom_entries(frozen: Mapping[str, Any]) -> list[dict[str, Any]]:
    if not _custom_mode(frozen):
        return []
    raw_entries = frozen.get("customArms")
    if not isinstance(raw_entries, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw_entries:
        if not isinstance(entry, Mapping):
            continue
        arm_key = _opt_text(entry.get("armKey"), 32)
        label = _opt_text(entry.get("label"), 80)
        raw_scheme = entry.get("scheme")
        if arm_key is None or label is None or not isinstance(raw_scheme, Mapping):
            continue
        try:
            scheme = CustomArmScheme.model_validate(dict(raw_scheme))
        except ValueError:
            continue
        out.append(
            {
                "armKey": arm_key,
                "label": label,
                "scheme": scheme,
                "enabled": entry.get("enabled") is not False,
                "unavailableReason": _opt_text(entry.get("unavailableReason"), 160),
            }
        )
    return sorted(out, key=lambda item: str(item["armKey"]))


def _custom_arm_by_key(frozen: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(entry["armKey"]): entry for entry in _custom_entries(frozen)}


def _custom_arm_out(entry: Mapping[str, Any]) -> CustomArmOut:
    return CustomArmOut(
        arm_key=str(entry["armKey"]),
        label=str(entry["label"]),
        scheme=entry["scheme"],
        enabled=entry.get("enabled") is not False,
        unavailable_reason=entry.get("unavailableReason"),
    )


def _offline_reference_outs() -> list[OfflineReferenceOut]:
    return [OfflineReferenceOut(**item) for item in OFFLINE_REFERENCES]


def compute_snapshot_id(
    documents: Sequence[Mapping[str, Any]],
    embedding_models: Sequence[str],
) -> str:
    """规范文档版本清单与嵌入模型并集的 SHA-256 快照 ID。"""

    docs_norm = [
        {
            "documentId": str(d["documentId"]),
            "versionNo": int(d["versionNo"]),
            "fileHash": str(d["fileHash"] or ""),
            "chunkCount": int(d["chunkCount"]),
            "embeddingModels": sorted(str(x) for x in (d.get("embeddingModels") or ())),
        }
        for d in sorted(documents, key=lambda x: int(str(x["documentId"])))
    ]
    payload = {
        "schemaVersion": 1,
        "documents": docs_norm,
        "embeddingModels": sorted({str(m) for m in embedding_models if m is not None}),
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return "csnap_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_blind_alias_map(group_codes: Sequence[str], *, rng: Any = None) -> dict[str, str]:
    codes = sorted(set(group_codes))
    if not 1 <= len(codes) <= len(ALIAS_POOL):
        raise ValueError("group_codes size out of range for alias pool")
    pool = list(ALIAS_POOL)
    (rng or random.SystemRandom()).shuffle(pool)
    return {code: pool[idx] for idx, code in enumerate(codes)}


def build_run_order(group_codes: Sequence[str], *, seed: int) -> list[str]:
    order = sorted(set(group_codes))
    random.Random(seed).shuffle(order)
    return order


def is_group_masked(run_row: Mapping[str, Any], frozen: Mapping[str, Any]) -> bool:
    return bool(frozen.get("blind") is True and run_row.get("unlocked_at") is None)


def _project_scores(raw: Any) -> RatingScoresOut | None:
    data: Any = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw) if raw.strip() else None
        except ValueError:
            data = None
    if not isinstance(data, Mapping) or not data:
        return None
    fields = (
        ("requiredPointsTotal", "required_points_total"),
        ("requiredPointsHit", "required_points_hit"),
        ("citationPairsTotal", "citation_pairs_total"),
        ("citationPairsCorrect", "citation_pairs_correct"),
    )
    values = {py_name: _opt_int(data.get(alias), minimum=0) for alias, py_name in fields}
    if all(v is None for v in values.values()):
        return None
    return RatingScoresOut(**values)


def project_rating(row: Mapping[str, Any]) -> RatingOut:
    verdict = row.get("verdict")
    if verdict not in VERDICTS:
        raise ValueError("invalid rating verdict")
    return RatingOut(
        id=str(row["id"]),
        item_id=str(row["item_id"]),
        reviewer_id=str(row["reviewer_id"]),
        verdict=verdict,
        reason=_clean_text(row.get("reason"), 1000),
        scores=_project_scores(row.get("scores_text", row.get("scores"))),
        revision=int(row["revision"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def project_summary(
    run_row: Mapping[str, Any],
    *,
    frozen: Mapping[str, Any],
    item_rows: Sequence[Mapping[str, Any]] | None = None,
) -> ExperimentSummaryOut:
    groups_raw = run_row.get("groups")
    groups = [str(g) for g in groups_raw] if isinstance(groups_raw, list) else []
    custom_mode = _custom_mode(frozen)
    custom_entries = _custom_entries(frozen) if custom_mode else []
    blind = frozen.get("blind") is True
    group_masked = blind and run_row.get("unlocked_at") is None
    status = str(run_row["status"])
    if item_rows is not None:
        item_count = len(item_rows)
        succ = sum(1 for r in item_rows if r.get("status") == "succeeded")
        fail = sum(1 for r in item_rows if r.get("status") == "failed")
        canc = sum(1 for r in item_rows if r.get("status") == "cancelled")
    else:
        item_count = int(run_row.get("item_count", 0) or 0)
        succ = int(run_row.get("succeeded_count", 0) or 0)
        fail = int(run_row.get("failed_count", 0) or 0)
        canc = int(run_row.get("cancelled_count", 0) or 0)
    progress = (
        100
        if status in TERMINAL_RUN_STATUSES
        else (0 if item_count == 0 else int(round(100 * (succ + fail + canc) / item_count)))
    )
    kind = "offline" if run_row.get("kind") == "offline" else "sandbox"
    note = NOTE_MASKED if group_masked else (NOTE_OFFLINE if kind == "offline" else NOTE_SANDBOX)
    return ExperimentSummaryOut(
        run_id=str(run_row["id"]),
        question=_clean_text(run_row.get("question"), 1000),
        kind=kind,
        status=status,
        mode="custom" if custom_mode else "legacy",
        custom_arms=[_custom_arm_out(entry) for entry in custom_entries]
        if custom_mode
        else None,
        offline_references=_offline_reference_outs() if custom_mode else None,
        groups=[]
        if group_masked or custom_mode
        else sorted(
            groups, key=lambda g: ALL_GROUP_ORDER.index(g) if g in ALL_GROUP_ORDER else 99
        ),
        group_count=len(custom_entries) if custom_mode else len(groups),
        blind=blind,
        group_masked=group_masked,
        unlocked_at=run_row.get("unlocked_at"),
        parent_run_id=str(run_row["parent_run_id"])
        if run_row.get("parent_run_id") is not None
        else None,
        estimated_calls=int(run_row.get("estimated_calls", 0) or 0),
        revision=int(run_row["revision"]),
        item_count=item_count,
        succeeded_item_count=succ,
        failed_item_count=fail,
        cancelled_item_count=canc,
        progress=progress,
        created_by=str(run_row["created_by"]),
        created_by_name=_opt_text(run_row.get("created_by_name"), 120)
        or str(run_row["created_by"]),
        created_at=run_row["created_at"],
        started_at=run_row.get("started_at"),
        finished_at=run_row.get("finished_at"),
        updated_at=run_row["updated_at"],
        note=note,
    )


def _project_arm_params(raw: Mapping[str, Any]) -> ArmParamsPublicOut:
    refusal = raw.get("refusalPolicy")
    return ArmParamsPublicOut(
        evidence_top_k=_opt_int(raw.get("evidenceTopK"), minimum=1) or 1,
        similarity_threshold=_ratio_float(raw.get("similarityThreshold")),
        rerank_threshold=_ratio_float(raw.get("rerankThreshold")),
        rerank_executed=raw.get("rerankExecuted") is True,
        vector_candidate_limit=_opt_int(raw.get("vectorCandidateLimit"), minimum=1),
        fulltext_candidate_limit=_opt_int(raw.get("fulltextCandidateLimit"), minimum=1),
        rrf_k=_opt_int(raw.get("rrfK"), minimum=1),
        fusion_limit=_opt_int(raw.get("fusionLimit"), minimum=1),
        verify_sentences=raw.get("verifySentences") is True,
        refusal_policy=refusal
        if refusal in ("empty_evidence_only", "full")
        else "empty_evidence_only",
        faq_shortcut_enabled=False,
        recommendation_enabled=False,
        shared_cache_enabled=False,
    )


def project_frozen_spec(
    frozen: Mapping[str, Any],
    *,
    group_masked: bool,
    blind_alias_for_item: Mapping[str, str],
    all_group_codes: Sequence[str],
) -> FrozenSpecPublicOut:
    config_snapshot = RagConfig.model_validate(frozen.get("configSnapshot")).model_dump(
        by_alias=True
    )
    corpus_raw = frozen.get("corpus") if isinstance(frozen.get("corpus"), Mapping) else {}
    models_raw = frozen.get("models") if isinstance(frozen.get("models"), Mapping) else {}
    context_raw = frozen.get("context") if isinstance(frozen.get("context"), Mapping) else {}
    budget_raw = frozen.get("budget") if isinstance(frozen.get("budget"), Mapping) else {}
    prompt_raw = frozen.get("prompt") if isinstance(frozen.get("prompt"), Mapping) else {}
    arms_raw = frozen.get("arms") if isinstance(frozen.get("arms"), Mapping) else {}

    docs_out: list[CorpusDocumentPublicOut] = []
    raw_docs = corpus_raw.get("documents")
    if isinstance(raw_docs, list):
        for entry in raw_docs[:5000]:
            if not isinstance(entry, Mapping):
                continue
            doc_id = _pos_id_str(entry.get("documentId"))
            vno = _pos_int(entry.get("versionNo"))
            if doc_id is None or vno is None:
                continue
            fh = entry.get("fileHash")
            models_list = entry.get("embeddingModels")
            docs_out.append(
                CorpusDocumentPublicOut(
                    document_id=doc_id,
                    version_no=vno,
                    file_hash=fh if isinstance(fh, str) and _HEX64_RE.fullmatch(fh) else "",
                    chunk_count=_opt_int(entry.get("chunkCount"), minimum=0) or 0,
                    embedding_models=[
                        m[:80]
                        for m in (models_list if isinstance(models_list, list) else [])
                        if isinstance(m, str)
                    ][:10],
                )
            )

    emb_models_raw = corpus_raw.get("embeddingModels")
    emb_models = [
        m[:80]
        for m in (emb_models_raw if isinstance(emb_models_raw, list) else [])
        if isinstance(m, str)
    ][:10]
    em_dim = _pos_int(corpus_raw.get("embeddingDimension")) or 1024
    space_matched = corpus_raw.get("embeddingSpaceMatched")
    space_matched_val = space_matched if isinstance(space_matched, bool) else None

    fixed_turns: list[FixedTurnPublicOut] = []
    raw_turns = context_raw.get("fixedTurns")
    if isinstance(raw_turns, list):
        for entry in raw_turns[:10]:
            if not isinstance(entry, Mapping):
                continue
            u_seq = _pos_int(entry.get("userSeq"))
            if u_seq is None:
                continue
            outcome = entry.get("outcome")
            fixed_turns.append(
                FixedTurnPublicOut(
                    user_seq=u_seq,
                    question=_clean_text(entry.get("question"), 1000, allow_newline=True),
                    answer=_clean_text(entry.get("answer"), 4000, allow_newline=True),
                    outcome=outcome if outcome in _OUTCOMES else None,
                )
            )
    base_raw = (
        context_raw.get("baseFrame") if isinstance(context_raw.get("baseFrame"), Mapping) else {}
    )

    budget_out = BudgetPublicOut(
        estimated_calls=_opt_int(budget_raw.get("estimatedCalls"), minimum=0) or 0,
        max_llm_calls=_opt_int(budget_raw.get("maxLlmCalls"), minimum=0) or 0,
        max_batch_calls=_opt_int(budget_raw.get("maxBatchCalls"), minimum=0) or 0,
        input_token_budget_per_call=_opt_int(budget_raw.get("inputTokenBudgetPerCall"), minimum=0)
        or 0,
        max_tokens_per_call=_opt_int(budget_raw.get("maxTokensPerCall"), minimum=0) or 0,
        input_price_per_million_tokens=_nonneg_float(budget_raw.get("inputPricePerMillionTokens")),
        output_price_per_million_tokens=_nonneg_float(
            budget_raw.get("outputPricePerMillionTokens")
        ),
        currency=_opt_text(budget_raw.get("currency"), 10) or "CNY",
        price_date=(
            budget_raw.get("priceDate")
            if isinstance(budget_raw.get("priceDate"), str)
            and _DATE_RE.fullmatch(budget_raw["priceDate"])
            else None
        ),
        prices_configured=budget_raw.get("pricesConfigured") is True,
        max_estimated_cost=_nonneg_float(budget_raw.get("maxEstimatedCost")),
    )

    custom_mode = _custom_mode(frozen)
    custom_entries = _custom_entries(frozen) if custom_mode else []
    codes = [c for c in all_group_codes if c in ALL_GROUP_ORDER]
    arms_items: list[ArmParamsPublicItemOut] = []
    if custom_mode:
        for entry in custom_entries:
            arm_key = str(entry["armKey"])
            raw_params = arms_raw.get(arm_key)
            if not isinstance(raw_params, Mapping):
                raw_params = {}
            arms_items.append(
                ArmParamsPublicItemOut(
                    group_code=str(entry["armKey"]),
                    group_label=str(entry["label"]),
                    params=_project_arm_params(raw_params),
                )
            )
    elif group_masked:
        pairs = []
        for code in codes:
            alias = blind_alias_for_item.get(code)
            label = alias if isinstance(alias, str) and alias else "匿名方案"
            pairs.append((label, code))
        pairs.sort(key=lambda pair: pair[0])
        for label, code in pairs:
            raw_params = arms_raw.get(code) if isinstance(arms_raw.get(code), Mapping) else {}
            arms_items.append(
                ArmParamsPublicItemOut(
                    group_code=None, group_label=label, params=_project_arm_params(raw_params)
                )
            )
    else:
        for code in sorted(codes):
            raw_params = arms_raw.get(code) if isinstance(arms_raw.get(code), Mapping) else {}
            arms_items.append(
                ArmParamsPublicItemOut(
                    group_code=code,
                    group_label=ARM_LABELS.get(code, "未知方案"),
                    params=_project_arm_params(raw_params),
                )
            )

    as_of_raw = frozen.get("asOf")
    topic_raw = context_raw.get("topicId")
    topic_str = _pos_id_str(topic_raw)
    ctx_turns = config_snapshot.get("contextTurns", 5)
    return FrozenSpecPublicOut(
        schema_version=1,
        mode="custom" if custom_mode else "legacy",
        custom_schema_version=(
            _opt_text(frozen.get("customSchemaVersion"), 40) if custom_mode else None
        ),
        custom_arms=[_custom_arm_out(entry) for entry in custom_entries],
        blind=frozen.get("blind") is True,
        as_of=as_of_raw,
        snapshot_id=_opt_text(corpus_raw.get("snapshotId"), 80) or "",
        config_version_no=_pos_int(frozen.get("configVersionNo")) or 1,
        config_snapshot=config_snapshot,
        config_source=_opt_text(frozen.get("configSource"), 40) or "",
        clarify_rule_version=_opt_text(frozen.get("clarifyRuleVersion"), 60) or "",
        prompt_version=_opt_text(prompt_raw.get("promptVersion"), 60) or "",
        corpus=CorpusPublicOut(
            snapshot_id=_opt_text(corpus_raw.get("snapshotId"), 80) or "",
            index_version=_opt_text(corpus_raw.get("indexVersion"), 80) or "",
            embedding_model_id=_opt_text(corpus_raw.get("embeddingModelId"), 80),
            embedding_dimension=em_dim,
            embedding_models=emb_models,
            embedding_space_matched=space_matched_val,
            document_count=_opt_int(corpus_raw.get("documentCount"), minimum=0) or 0,
            chunk_count=_opt_int(corpus_raw.get("chunkCount"), minimum=0) or 0,
            documents=docs_out,
        ),
        models=ModelsPublicOut(
            provider=_opt_text(models_raw.get("provider"), 40) or "deepseek",
            model_id=_opt_text(models_raw.get("modelId"), 120),
            model_configured=models_raw.get("modelConfigured") is True,
            max_tokens=_pos_int(models_raw.get("maxTokens")) or 2048,
            allow_failover=models_raw.get("allowFailover") is True,
        ),
        context=ContextPublicOut(
            identity_mode="question_only",
            topic_id=topic_str,
            context_turns=int(ctx_turns)
            if isinstance(ctx_turns, int) and not isinstance(ctx_turns, bool)
            else 5,
            fixed_turns=fixed_turns,
            base_frame=BaseFramePublicOut(
                audience=_opt_text(base_raw.get("audience"), 40),
                grade=_opt_int(base_raw.get("grade"), minimum=1),
                campus=_opt_text(base_raw.get("campus"), 40),
                matter=_opt_text(base_raw.get("matter"), 40),
            ),
        ),
        budget=budget_out,
        arms=arms_items,
    )


def project_citations_snapshot(
    raw: Mapping[str, Any],
    *,
    item_status: str,
    arm_group_code: str,
) -> CitationsSnapshotOut:
    chain_mode = raw.get("chainMode")
    chain_val = chain_mode if chain_mode in _CHAIN_MODES else "not_run"
    basis = raw.get("outcomeBasis")
    basis_val = basis if basis in _OUTCOME_BASES else None
    sv = raw.get("sentenceVerification")
    sv_val = sv if sv in _SENTENCE_VERIF else "unknown"
    sem = raw.get("citationSemantics")
    sem_val = sem if sem in _CITATION_SEMANTICS else "none"
    rk = raw.get("rankKind")
    rk_val = rk if rk in _RANK_KINDS else "not_applicable"
    evidence_applicable = arm_group_code != "A" and raw.get("evidenceApplicable") is True

    candidates: list[CandidateEvidenceOut] = []
    raw_cands = raw.get("candidates")
    if evidence_applicable and isinstance(raw_cands, list):
        for entry in raw_cands[:20]:
            if not isinstance(entry, Mapping):
                continue
            chunk_id = _pos_id_str(entry.get("chunkId"))
            doc_id = _pos_id_str(entry.get("documentId"))
            vno = _pos_int(entry.get("versionNo"))
            rank = _pos_int(entry.get("rank"))
            if chunk_id is None or doc_id is None or vno is None or rank is None or rank > 20:
                continue
            content = _clean_text(entry.get("content"), 20000, allow_newline=True)
            excerpt = _clean_text(entry.get("excerpt"), 240) or content[:240]
            page_no = _pos_int(entry.get("pageNo"))
            page_end = _pos_int(entry.get("pageEnd"))
            if page_no is not None and page_end is not None and page_end < page_no:
                page_end = None
            c_rk = entry.get("rankKind")
            c_rk_val = c_rk if c_rk in _RANK_KINDS else rk_val
            kept = entry.get("kept") is True
            drop_reason = entry.get("dropReason")
            candidates.append(
                CandidateEvidenceOut(
                    chunk_id=chunk_id,
                    document_id=doc_id,
                    version_no=vno,
                    doc_title=_opt_text(entry.get("docTitle"), 255) or "未命名文档",
                    section_title=_opt_text(entry.get("sectionTitle"), 255),
                    page_no=page_no,
                    page_end=page_end,
                    content=content,
                    excerpt=excerpt,
                    rank=rank,
                    rank_kind=c_rk_val,
                    vec_rank=_pos_int(entry.get("vecRank")),
                    vec_score=_finite_float(entry.get("vecScore")),
                    text_rank=_pos_int(entry.get("textRank")),
                    text_score=_finite_float(entry.get("textScore")),
                    rrf_score=_finite_float(entry.get("rrfScore")),
                    rerank_score=_finite_float(entry.get("rerankScore")),
                    policy_excluded=entry.get("policyExcluded") is True,
                    kept=kept,
                    input_rank=_pos_int(entry.get("inputRank")) if kept else None,
                    drop_reason=(
                        drop_reason if (not kept and drop_reason in _DROP_REASONS) else None
                    ),
                    rerank_engine=_opt_text(entry.get("rerankEngine"), 40),
                    scheme_version=_opt_text(entry.get("schemeVersion"), 40),
                    bm25_alpha=_ratio_float(entry.get("bm25Alpha")),
                )
            )

    citations: list[CitationRefOut] = []
    raw_cits = raw.get("citations")
    if item_status == "succeeded" and sem_val != "none" and isinstance(raw_cits, list):
        for entry in raw_cits[:20]:
            if not isinstance(entry, Mapping):
                continue
            chunk_id = _pos_id_str(entry.get("chunkId"))
            doc_id = _pos_id_str(entry.get("documentId"))
            vno = _pos_int(entry.get("versionNo"))
            rank = _pos_int(entry.get("rank"))
            if chunk_id is None or doc_id is None or vno is None or rank is None:
                continue
            citations.append(
                CitationRefOut(
                    rank=rank,
                    chunk_id=chunk_id,
                    document_id=doc_id,
                    version_no=vno,
                    score=_finite_float(entry.get("score")),
                    verified=(chain_val == "verified_full"),
                )
            )

    return CitationsSnapshotOut(
        chain_mode=chain_val,
        outcome_basis=basis_val,
        sentence_verification=sv_val,
        citation_semantics=sem_val,
        evidence_applicable=evidence_applicable,
        rank_kind=rk_val,
        candidates=candidates,
        citations=citations,
    )


def project_stage_metrics(
    raw: Mapping[str, Any],
    *,
    item_status: str,
    chain_mode: str,
) -> StageMetricsOut:
    raw_stages = raw.get("stages")
    stage_map: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_stages, list):
        for entry in raw_stages:
            if isinstance(entry, Mapping) and isinstance(entry.get("stage"), str):
                stage_map[entry["stage"]] = entry
    stages: list[StageTimingOut] = []
    for name in STAGE_ORDER:
        entry = stage_map.get(name)
        if entry is None:
            stages.append(
                StageTimingOut(
                    stage=name,
                    status="unknown",
                    ms=None,
                    reason="not_started" if item_status == "queued" else "stage_not_recorded",
                )
            )
            continue
        st = entry.get("status")
        st_val = st if st in _STAGE_STATUSES else "unknown"
        ms_val = (
            _opt_int(entry.get("ms"), minimum=0)
            if st_val in ("completed", "error", "cancelled")
            else None
        )
        reason_raw = entry.get("reason")
        reason_val = (
            reason_raw if isinstance(reason_raw, str) and _REASON_RE.fullmatch(reason_raw) else None
        )
        stages.append(StageTimingOut(stage=name, status=st_val, ms=ms_val, reason=reason_val))

    ret_raw = raw.get("retrieval") if isinstance(raw.get("retrieval"), Mapping) else {}
    rr_raw = raw.get("rerank") if isinstance(raw.get("rerank"), Mapping) else {}
    vf_raw = raw.get("verify") if isinstance(raw.get("verify"), Mapping) else {}
    usage_raw = raw.get("usage") if isinstance(raw.get("usage"), Mapping) else {}
    cost_raw = raw.get("cost") if isinstance(raw.get("cost"), Mapping) else {}
    frame_raw = raw.get("frameEffective") if isinstance(raw.get("frameEffective"), Mapping) else {}

    vec_exec = ret_raw.get("vectorExecuted") is True
    ft_exec = ret_raw.get("fulltextExecuted") is True
    rr_exec = rr_raw.get("executed") is True
    vf_exec = vf_raw.get("executed") is True

    blocked_reasons: dict[str, int] = {}
    br_raw = vf_raw.get("blockedReasons")
    if isinstance(br_raw, Mapping):
        for key in sorted(k for k in br_raw if isinstance(k, str) and _REASON_KEY_RE.fullmatch(k))[
            :20
        ]:
            val = _opt_int(br_raw[key], minimum=0)
            if val is not None:
                blocked_reasons[key] = val

    prompt_tokens = _opt_int(usage_raw.get("promptTokens"), minimum=0)
    completion_tokens = _opt_int(usage_raw.get("completionTokens"), minimum=0)
    total_tokens = _opt_int(usage_raw.get("totalTokens"), minimum=0)
    cost_amount = _nonneg_float(cost_raw.get("amount"))
    if prompt_tokens is None or completion_tokens is None:
        cost_amount = None

    attempts: list[ModelAttemptOut] = []
    raw_attempts = raw.get("modelAttempts")
    if isinstance(raw_attempts, list):
        for entry in raw_attempts[:20]:
            if not isinstance(entry, Mapping):
                continue
            st_code = _opt_int(entry.get("status"), minimum=100)
            if st_code is not None and st_code > 599:
                st_code = None
            attempts.append(
                ModelAttemptOut(
                    route_name=_opt_text(entry.get("routeName"), 80),
                    model=_opt_text(entry.get("model"), 120),
                    ok=entry.get("ok") is True,
                    category=_opt_text(entry.get("category"), 64),
                    status=st_code,
                    latency_ms=_opt_int(entry.get("latencyMs"), minimum=0),
                    prompt_tokens=_opt_int(entry.get("promptTokens"), minimum=0),
                    completion_tokens=_opt_int(entry.get("completionTokens"), minimum=0),
                    total_tokens=_opt_int(entry.get("totalTokens"), minimum=0),
                    selected=entry.get("selected") is True,
                )
            )

    audience = frame_raw.get("audience")
    audience_val = audience if audience in ("undergraduate", "graduate", "staff") else None
    as_of = frame_raw.get("asOf")
    as_of_val = as_of if isinstance(as_of, str) and _DATE_RE.fullmatch(as_of) else None
    drifted = raw.get("corpusDrifted") if isinstance(raw.get("corpusDrifted"), bool) else None
    drift_snap = raw.get("corpusDriftSnapshotId")
    drift_snap_val = (
        drift_snap
        if (drifted is True and isinstance(drift_snap, str) and _CS_SNAP_RE.fullmatch(drift_snap))
        else None
    )
    crv = raw.get("clarifyRuleVersion")
    crv_val = crv if isinstance(crv, str) and _VERSION_RE.fullmatch(crv) else None

    return StageMetricsOut(
        stages=stages,
        retrieval=RetrievalMetricsOut(
            vector_executed=vec_exec,
            fulltext_executed=ft_exec,
            vector_count=_opt_int(ret_raw.get("vectorCount"), minimum=0) if vec_exec else None,
            fulltext_count=_opt_int(ret_raw.get("fulltextCount"), minimum=0) if ft_exec else None,
            rrf_top_count=_opt_int(ret_raw.get("rrfTopCount"), minimum=0),
            policy_excluded_count=_opt_int(ret_raw.get("policyExcludedCount"), minimum=0),
            embedding_model_id=_opt_text(ret_raw.get("embeddingModelId"), 80),
            embedding_space_matched=(
                ret_raw.get("embeddingSpaceMatched")
                if isinstance(ret_raw.get("embeddingSpaceMatched"), bool)
                else None
            ),
        ),
        rerank=RerankMetricsOut(
            executed=rr_exec,
            threshold=_ratio_float(rr_raw.get("threshold")),
            before_count=_opt_int(rr_raw.get("beforeCount"), minimum=0) if rr_exec else None,
            kept_count=_opt_int(rr_raw.get("keptCount"), minimum=0) if rr_exec else None,
            model_id=_opt_text(rr_raw.get("modelId"), 80),
            engine=_opt_text(rr_raw.get("engine"), 40),
            scheme_version=_opt_text(rr_raw.get("schemeVersion"), 40),
            bm25_alpha=_ratio_float(rr_raw.get("bm25Alpha")),
        ),
        verify=VerifyMetricsOut(
            executed=vf_exec,
            passed_count=_opt_int(vf_raw.get("passedCount"), minimum=0) if vf_exec else None,
            blocked_count=_opt_int(vf_raw.get("blockedCount"), minimum=0) if vf_exec else None,
            blocked_reasons=blocked_reasons,
        ),
        latency_ms=_opt_int(raw.get("latencyMs"), minimum=0)
        if item_status not in ("queued", "running")
        else None,
        first_token_ms=_opt_int(raw.get("firstTokenMs"), minimum=0)
        if chain_mode == "verified_full"
        else None,
        first_sentence_ms=_opt_int(raw.get("firstSentenceMs"), minimum=0),
        first_raw_token_ms=_opt_int(raw.get("firstRawTokenMs"), minimum=0),
        usage=TokenUsageOut(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        ),
        cost=CostOut(
            currency=_opt_text(cost_raw.get("currency"), 10) or "CNY",
            amount=cost_amount,
            input_unit_price=_nonneg_float(cost_raw.get("inputUnitPrice")),
            output_unit_price=_nonneg_float(cost_raw.get("outputUnitPrice")),
            price_date=(
                cost_raw.get("priceDate")
                if isinstance(cost_raw.get("priceDate"), str)
                and _DATE_RE.fullmatch(cost_raw["priceDate"])
                else None
            ),
        ),
        model_requested=_opt_text(raw.get("modelRequested"), 120),
        model_actual=_opt_text(raw.get("modelActual"), 120),
        model_route_name=_opt_text(raw.get("modelRouteName"), 80),
        model_attempts=attempts,
        frame_effective=FrameSummaryOut(
            topic_id=_pos_id_str(frame_raw.get("topicId")),
            audience=audience_val,
            grade=_opt_int(frame_raw.get("grade"), minimum=1),
            campus=_opt_text(frame_raw.get("campus"), 20),
            matter=_opt_text(frame_raw.get("matter"), 40),
            as_of=as_of_val,
        ),
        clarify_rule_version=crv_val,
        corpus_drifted=drifted,
        corpus_drift_snapshot_id=drift_snap_val,
        error_message=_opt_text(raw.get("errorMessage"), 200) if item_status == "failed" else None,
    )


def project_item(
    item_row: Mapping[str, Any],
    *,
    frozen: Mapping[str, Any],
    group_masked: bool,
    actor_id: int,
    visible_ratings: Sequence[Mapping[str, Any]],
    rating_count: int,
    needs_arbitration: bool,
) -> ExperimentItemOut:
    group_code = str(item_row["group_code"])
    custom_entry = _custom_arm_by_key(frozen).get(group_code)
    blind_map = (
        frozen.get("blindAliasMap") if isinstance(frozen.get("blindAliasMap"), Mapping) else {}
    )
    alias_raw = blind_map.get(group_code)
    custom_label = str(custom_entry["label"]) if custom_entry is not None else None
    fallback_alias = (
        (custom_label or group_code) if not group_masked else "匿名方案"
    )
    arm_alias = alias_raw if isinstance(alias_raw, str) and alias_raw else fallback_alias
    group_label = (
        arm_alias
        if group_masked
        else (custom_label or ARM_LABELS.get(group_code, "未知方案"))
    )

    status = str(item_row["status"])
    raw_cs = item_row.get("citations_snapshot")
    if isinstance(raw_cs, str):
        try:
            cs_dict = json.loads(raw_cs)
        except ValueError:
            cs_dict = {}
    else:
        cs_dict = raw_cs if isinstance(raw_cs, Mapping) else {}
    cs_out = project_citations_snapshot(
        cs_dict, item_status=status, arm_group_code=group_code
    )
    raw_sm = item_row.get("stage_metrics")
    if isinstance(raw_sm, str):
        try:
            sm_dict = json.loads(raw_sm)
        except ValueError:
            sm_dict = {}
    else:
        sm_dict = raw_sm if isinstance(raw_sm, Mapping) else {}
    sm_out = project_stage_metrics(sm_dict, item_status=status, chain_mode=cs_out.chain_mode)

    if group_masked:
        my_rows = [r for r in visible_ratings if int(r["reviewer_id"]) == actor_id]
    else:
        my_rows = list(visible_ratings)
    ratings_out = [project_rating(r) for r in my_rows]
    mine_out = next((project_rating(r) for r in my_rows if int(r["reviewer_id"]) == actor_id), None)

    outcome = item_row.get("outcome") if status == "succeeded" else None
    outcome_val = outcome if outcome in _OUTCOMES else None
    err_code = item_row.get("error_code")
    error_val = (
        err_code
        if status == "failed" and isinstance(err_code, str) and _ERR_CODE_RE.fullmatch(err_code)
        else None
    )
    fv = item_row.get("final_verdict")
    fv_val = fv if (not group_masked and status == "succeeded" and fv in VERDICTS) else None

    return ExperimentItemOut(
        item_id=str(item_row["id"]),
        run_id=str(item_row["run_id"]),
        group_code=None if group_masked else group_code,
        arm_alias=arm_alias,
        group_label=group_label,
        status=status,
        outcome=outcome_val,
        visible_answer=_clean_text(item_row.get("visible_answer"), 50000, allow_newline=True),
        citations_snapshot=cs_out,
        stage_metrics=sm_out,
        error_code=error_val,
        final_verdict=fv_val,
        my_rating=mine_out,
        ratings=ratings_out,
        rating_count=int(rating_count),
        needs_arbitration=bool(needs_arbitration),
        revision=int(item_row["revision"]),
        started_at=item_row.get("started_at"),
        finished_at=item_row.get("finished_at"),
        created_at=item_row["created_at"],
        updated_at=item_row["updated_at"],
    )


def project_rerun_info(
    run_row: Mapping[str, Any],
    items_rows: Sequence[Mapping[str, Any]],
) -> RerunInfoOut | None:
    parent_id = run_row.get("parent_run_id")
    if parent_id is None:
        return None
    codes = sorted({str(r["group_code"]) for r in items_rows})
    return RerunInfoOut(parent_run_id=str(parent_id), target_groups=codes)


def fixed_blind_notice() -> str:
    return BLIND_NOTICE


def detail_notice_text() -> str:
    return DETAIL_NOTICE
