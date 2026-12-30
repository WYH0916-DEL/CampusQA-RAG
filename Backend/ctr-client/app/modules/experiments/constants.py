"""FR-A13 实验臂参数、固定常量、文案与预算纯计算。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from campusqa_shared.rag.config import RagConfig

BEIJING = timezone(timedelta(hours=8), name="Asia/Shanghai")

UNIT_CALLS: dict[str, int] = {"B": 1, "C": 2, "D": 2, "E": 3, "F": 3}
GROUP_ORDER: tuple[str, ...] = ("B", "C", "D", "E", "F")
ALL_GROUP_ORDER: tuple[str, ...] = ("A", "B", "C", "D", "E", "F")
CUSTOM_SCHEMA_VERSION = "custom-arm-v1"
CUSTOM_ENGINE_UNIT_CALLS: dict[str, int] = {
    "disabled": 2,
    "bm25_rrf": 2,
    "bge_reranker_v2_m3": 3,
}
OFFLINE_REFERENCES: tuple[dict[str, Any], ...] = (
    {
        "armKey": "E2",
        "label": "E2 原型离线归档",
        "source": "archive",
        "online": False,
        "metricBasis": "fixed_pool10",
        "note": "仅离线归档参考，不计入本轮在线预算、延迟或排行榜",
    },
    {
        "armKey": "E3",
        "label": "E3 原型离线归档",
        "source": "archive",
        "online": False,
        "metricBasis": "fixed_pool10",
        "note": "仅离线归档参考，不可与本轮在线延迟直接比较",
    },
    {
        "armKey": "E4",
        "label": "ColBERT E4 原型离线归档",
        "source": "archive",
        "online": False,
        "metricBasis": "fixed_pool10",
        "note": "仅离线只读归档，不可与本轮在线延迟直接比较",
    },
)

ARM_LABELS: dict[str, str] = {
    "A": "A 组 · 仅模型直答（离线归档）",
    "B": "B 组 · 仅全文检索",
    "C": "C 组 · 仅向量检索",
    "D": "D 组 · 混合检索不重排",
    "E": "E 组 · 混合检索加重排",
    "F": "F 组 · 完整主链方案",
}
ARM_SUMMARY = "关闭推荐、FAQ 直答与跨组共享缓存；统一政策过滤、查询改写、知识块版本与引用提示格式。"

ALIAS_POOL: tuple[str, ...] = ("方案甲", "方案乙", "方案丙", "方案丁", "方案戊", "方案己")
INPUT_TOKEN_BUDGET_PER_CALL = 6000
INDEX_VERSION = "hnsw-cosine+tsvector-simple-v1"
STAGE_ORDER: tuple[str, ...] = ("scope", "rewrite", "retrieve", "rerank", "generate", "verify")
VERDICTS: tuple[str, ...] = ("correct", "partial", "incorrect", "ungrounded")

TERMINAL_RUN_STATUSES = frozenset({"succeeded", "partial_failed", "failed", "cancelled"})
TERMINAL_ITEM_STATUSES = frozenset({"succeeded", "failed", "cancelled"})

NOTE_MASKED = "盲测封存中：组别已匿名打乱，解封前不展示真实组名与他人评分；结果不作办事依据。"
NOTE_OFFLINE = "已归档离线对照批次，结果不作办事依据。"
NOTE_SANDBOX = "在线隔离沙盒批次，不进入线上历史与统计，结果不作办事依据。"
DETAIL_NOTICE = "实验结果仅用于算法对照与评测复盘，不作办事依据。"
BLIND_NOTICE = "盲测封存中：组别已匿名打乱，解封前不展示真实组名与他人评分。"

ERROR_MESSAGES: dict[str, str] = {
    "LLM_UNAVAILABLE": "模型生成服务未配置、不可用或返回异常",
    "RERANK_UNAVAILABLE": "重排服务不可用或返回异常",
    "EMBEDDING_UNAVAILABLE": "向量嵌入服务不可用或返回异常",
    "EMBEDDING_MODEL_MISMATCH": "查询嵌入模型空间与已发布语料向量空间不一致",
    "RETRIEVE_UNAVAILABLE": "双路检索存储查询失败",
    "EXPERIMENT_TIMEOUT": "单组实验执行超出时间预算",
    "UNAVAILABLE": "执行进程失联或租约超时，未自动重跑模型",
}


def estimated_calls_for(target_groups: list[str]) -> int:
    """按 UNIT_CALLS 精确计算计划上限调用数（含嵌入与重排原语）。"""

    return sum(UNIT_CALLS[g] for g in target_groups)


def custom_arm_unit_calls(scheme: Mapping[str, Any]) -> int:
    engine = str(scheme.get("rerankEngine") or "")
    if engine not in CUSTOM_ENGINE_UNIT_CALLS:
        raise ValueError(f"未知自定义重排引擎：{engine!r}")
    return CUSTOM_ENGINE_UNIT_CALLS[engine]


def prepare_custom_arms(custom_arms: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """规范化 2～6 个自定义臂；DB 直接存真实 armKey，不使用假槽位。"""

    ordered = sorted(
        (dict(item) for item in custom_arms),
        key=lambda item: str(item.get("armKey") or ""),
    )
    if not 2 <= len(ordered) <= 6:
        raise ValueError("customArms 至少 2 个且最多 6 个")
    prepared: list[dict[str, Any]] = []
    for item in ordered:
        raw_scheme = item.get("scheme")
        if not isinstance(raw_scheme, Mapping):
            raise ValueError("自定义臂 scheme 必须为对象")
        scheme = dict(raw_scheme)
        scheme.setdefault("retrieval", "rrf")
        scheme.setdefault("topK", 5)
        if scheme.get("rerankEngine") == "bm25_rrf":
            scheme.setdefault("bm25Alpha", 0.3)
        prepared.append(
            {
                "armKey": str(item["armKey"]),
                "label": str(item["label"]),
                "scheme": scheme,
                "enabled": True,
                "unavailableReason": None,
            }
        )
    return prepared


def custom_arm_params_for(scheme: Mapping[str, Any], config: RagConfig) -> dict[str, Any]:
    engine = str(scheme.get("rerankEngine") or "")
    if engine not in CUSTOM_ENGINE_UNIT_CALLS:
        raise ValueError(f"未知自定义重排引擎：{engine!r}")
    rerank_executed = engine != "disabled"
    return {
        "evidenceTopK": int(scheme.get("topK") or config.top_k),
        "similarityThreshold": float(config.similarity_threshold),
        "rerankThreshold": (
            float(config.rerank_threshold) if engine == "bge_reranker_v2_m3" else None
        ),
        "rerankExecuted": rerank_executed,
        "vectorCandidateLimit": 50,
        "fulltextCandidateLimit": 50,
        "rrfK": 60,
        "fusionLimit": 20,
        "verifySentences": False,
        "refusalPolicy": "empty_evidence_only",
        "faqShortcutEnabled": False,
        "recommendationEnabled": False,
        "sharedCacheEnabled": False,
    }


def arm_params_for(group_code: str, config: RagConfig) -> dict[str, Any]:
    """生成指定臂的 13 键冻结参数对象（E/F 强制重排且默认走各自校验口径）。"""

    is_vector = group_code in {"C", "D", "E", "F"}
    is_dual = group_code in {"D", "E", "F"}
    use_rerank = group_code in {"E", "F"}
    is_full_chain = group_code == "F"
    return {
        "evidenceTopK": int(config.top_k),
        "similarityThreshold": float(config.similarity_threshold) if is_vector else None,
        "rerankThreshold": float(config.rerank_threshold) if use_rerank else None,
        "rerankExecuted": use_rerank,
        "vectorCandidateLimit": 50 if is_vector else None,
        "fulltextCandidateLimit": 50 if group_code != "C" else None,
        "rrfK": 60 if is_dual else None,
        "fusionLimit": 20 if is_dual else None,
        "verifySentences": is_full_chain,
        "refusalPolicy": "full" if is_full_chain else "empty_evidence_only",
        "faqShortcutEnabled": False,
        "recommendationEnabled": False,
        "sharedCacheEnabled": False,
    }


def build_arms_map(groups: list[str], config: RagConfig) -> dict[str, Any]:
    return {g: arm_params_for(g, config) for g in groups}


def compute_max_estimated_cost(
    max_llm_calls: int,
    *,
    input_price: float | None,
    output_price: float | None,
    max_tokens: int,
    input_budget: int = INPUT_TOKEN_BUDGET_PER_CALL,
) -> float | None:
    """仅按最大 LLM 生成次数乘单价估算费用上限；单价缺失返回 None。"""

    if input_price is None or output_price is None:
        return None
    per_call = (
        Decimal(input_budget) * Decimal(str(input_price))
        + Decimal(max_tokens) * Decimal(str(output_price))
    ) / Decimal(1_000_000)
    total = (Decimal(max_llm_calls) * per_call).quantize(Decimal("0.000001"), ROUND_HALF_UP)
    return float(total)


def compute_actual_cost(
    prompt_tokens: int | None,
    completion_tokens: int | None,
    *,
    input_price: float | None,
    output_price: float | None,
) -> float | None:
    """token 或单价任一未知时不折算实际费用，返回 None。"""

    if (
        prompt_tokens is None
        or completion_tokens is None
        or input_price is None
        or output_price is None
    ):
        return None
    cost = (
        Decimal(prompt_tokens) * Decimal(str(input_price))
        + Decimal(completion_tokens) * Decimal(str(output_price))
    ) / Decimal(1_000_000)
    return float(cost.quantize(Decimal("0.000001"), ROUND_HALF_UP))
