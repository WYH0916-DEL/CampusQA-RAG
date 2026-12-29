"""G5-A 离线 A～F 跑批执行器（仅 CLI/离线编排调用，不注册任何 HTTP 路由）。

隔离与复用原则：
- B～F 直接复用 `runner.ExperimentArmRunner.run_one`（只读检索 + 共享 RAG 原语 + 句级校验仅 F），
  只返回 `ArmRunResult`，绝不写 `chat_sessions/chat_messages`、feedback、热榜、知识缺口或通知。
- A 臂在现有在线执行器中被防御性拒绝（仅允许离线），此处按基线 5.8 用同一 `LlmRouter`
  主路由配置做纯模型直答：不检索、不嵌入、不提供 `<evidence>`，仅共享固定前文与帧条件。
- 金标绝不进入本模块或作为模型输入；`--blind-sealed` 输入严格白名单拒绝任何 gold_* 字段。
- `repository.py` 当前只有 `unlock_offline_run`（评分后解封）而无内部离线批次/明细导入方法，
  因此提供 `--export-offline-json` 导出与 `kind='offline'` 三表对齐结构；`--to-db` 明确拒绝直连。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import html
import json
import logging
import os
import random
import re
import sys
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing, suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
from campusqa_shared.llm.llm_errors import LlmError
from campusqa_shared.llm.llm_types import LlmStreamEventType
from campusqa_shared.llm.outbound_pii import redact_pii
from campusqa_shared.model_route_runtime import (
    build_primary_route_config,
    serialize_model_attempts,
)
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.context import build_context_window
from campusqa_shared.rag.contracts import PROMPT_VERSION, SemanticFrame
from campusqa_shared.rag.embeddings import EMBEDDING_DIMENSION
from campusqa_shared.rag.frame import FrameResolver
from campusqa_shared.rag.sentence import SentenceBuffer
from sqlalchemy import text

from app.modules.experiments.constants import (
    ALL_GROUP_ORDER,
    BEIJING,
    ERROR_MESSAGES,
    STAGE_ORDER,
    UNIT_CALLS,
    build_arms_map,
)
from app.modules.experiments.freeze import (
    build_corpus_frozen_block,
    build_frozen_spec,
    corpus_state_from_rows,
)
from app.modules.experiments.mapper import build_run_order
from app.modules.experiments.repository import ACTIVE_CONFIG_SQL, CORPUS_SNAPSHOT_SQL
from app.modules.experiments.runner import (
    ArmRunResult,
    ExperimentArmRunner,
    PostgresArmSearcher,
)

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 5
DEFAULT_TIMEOUT_SECONDS = 180.0
DEFAULT_SEED = 20261228
ARM_A_PROMPT_VERSION = "offline-arm-a-direct-v1"
ARM_A_SYSTEM_RULES = (
    "你是校园咨询助手。当前为无检索基线对照测试：不提供任何检索资料或政策原文，"
    "请直接依据你已有的通用知识回答用户问题；若无法确定或没有把握，请明确说明无法确认，"
    "不要编造具体条文编号、日期、金额或办理条件。只写简洁短句，不要虚构引用角标。"
)

SEALED_ALLOWED_ITEM_KEYS = frozenset({
    "itemkey", "itemid", "question", "fixedturns", "history",
    "context", "asof", "topicid", "identitymode", "baseframe",
})

_ERROR_CODE_SANITIZE_RE = re.compile(r"[^A-Z0-9_]")

# 可注入的单题执行 callable：(item, arm) -> ArmRunResult | Mapping | None
ArmCallFn = Callable[[Mapping[str, Any], str], Awaitable[Any]]


class OfflineEvalError(RuntimeError):
    """离线跑批配置或隔离规则错误。"""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _norm_key(key: Any) -> str:
    return "".join(ch for ch in str(key).lower() if ch.isalnum())


def _canonical_hash(obj: Any) -> str:
    raw = json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def arm_a_params() -> dict[str, Any]:
    return {
        "evidenceTopK": 0,
        "similarityThreshold": None,
        "rerankThreshold": None,
        "rerankExecuted": False,
        "vectorCandidateLimit": None,
        "fulltextCandidateLimit": None,
        "rrfK": None,
        "fusionLimit": None,
        "verifySentences": False,
        "refusalPolicy": "direct_no_evidence",
        "faqShortcutEnabled": False,
        "recommendationEnabled": False,
        "sharedCacheEnabled": False,
    }


def build_offline_arm_params(
    groups: Sequence[str], config: RagConfig
) -> dict[str, dict[str, Any]]:
    params = build_arms_map([g for g in groups if g != "A"], config) if any(
        g != "A" for g in groups
    ) else {}
    if "A" in groups:
        params["A"] = arm_a_params()
    return {g: params[g] for g in sorted(set(groups))}


def compute_batch_run_fingerprint(
    *,
    arm_params: Mapping[str, Mapping[str, Any]],
    model_id: str | None,
    prompt_version: str | None,
    corpus_snapshot_id: str | None,
    embedding_model_id: str | None = None,
    freeze_hash: str | None = None,
    as_of: str | None = None,
) -> str:
    return _canonical_hash({
        "armParams": {k: arm_params[k] for k in sorted(arm_params)},
        "modelId": model_id,
        "promptVersion": prompt_version,
        "corpusSnapshotId": corpus_snapshot_id,
        "embeddingModelId": embedding_model_id,
        "freezeHash": freeze_hash,
        "asOf": as_of,
    })


def build_offline_blind_group_map(
    arms: Sequence[str], *, seed: int | None = None
) -> dict[str, str]:
    """生成 {blindGroup: arm}（Group-01..Group-0N -> A～F）随机置换。"""
    codes = sorted(set(arms))
    for c in codes:
        if c not in ALL_GROUP_ORDER:
            raise OfflineEvalError(f"非法臂 {c}")
    if not codes:
        raise OfflineEvalError("arms 不能为空")
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    pool = list(codes)
    rng.shuffle(pool)
    return {f"Group-{i:02d}": arm for i, arm in enumerate(pool, 1)}


def validate_sealed_offline_items(items: Sequence[Mapping[str, Any]]) -> None:
    seen: set[str] = set()
    for idx, item in enumerate(items, 1):
        if not isinstance(item, Mapping):
            raise OfflineEvalError(f"盲题第 {idx} 条不是 JSON 对象")
        bad = [str(k) for k in item if _norm_key(k) not in SEALED_ALLOWED_ITEM_KEYS]
        if bad:
            raise OfflineEvalError(
                f"--blind-sealed 拒绝第 {idx} 条非白名单/疑似金标字段 {bad}（含 gold_* 一律中止）"
            )
        key = str(item.get("itemKey") or item.get("itemId") or "").strip()
        q = item.get("question")
        if not key or key in seen:
            raise OfflineEvalError(f"盲题 itemKey 缺失或重复：{key!r}")
        if not isinstance(q, str) or not q.strip():
            raise OfflineEvalError(f"盲题 {key} 的 question 为空")
        seen.add(key)


def load_offline_items(path: Path | str, *, blind_sealed: bool = False) -> list[dict[str, Any]]:
    p = Path(path)
    if p.is_dir():
        if blind_sealed:
            for f in sorted(p.iterdir()):
                if f.is_file() and (
                    "gold" in f.name.lower() or "金标" in f.name or "答案" in f.name
                ):
                    raise OfflineEvalError(f"盲题输入目录发现疑似金标文件 {f.name}，拒绝读取")
        files = sorted(list(p.glob("*.jsonl")) + list(p.glob("*.json")))
        items: list[dict[str, Any]] = []
        for f in files:
            items.extend(load_offline_items(f, blind_sealed=False))
        if blind_sealed:
            validate_sealed_offline_items(items)
        return _normalize_items(items)
    if p.suffix.lower() == ".jsonl":
        items = []
        with p.open("r", encoding="utf-8-sig") as f:
            for lineno, line in enumerate(f, 1):
                s = line.strip()
                if not s:
                    continue
                row = json.loads(s)
                if not isinstance(row, dict):
                    raise OfflineEvalError(f"{p} 第 {lineno} 行非 JSON 对象")
                items.append(row)
    else:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict) and isinstance(data.get("items"), list):
            items = data["items"]
        else:
            raise OfflineEvalError(f"{p} 须为 JSON 数组、含 items 对象或 JSONL")
    if blind_sealed:
        validate_sealed_offline_items(items)
    return _normalize_items(items)


def _normalize_items(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, raw in enumerate(items, 1):
        if not isinstance(raw, Mapping):
            raise OfflineEvalError(f"题目第 {idx} 条非对象")
        item = dict(raw)
        raw_key = item.get("itemKey") or item.get("item_key") or item.get("itemId")
        key = str(raw_key or f"Q{idx:03d}").strip()
        q = item.get("question")
        if not key or not isinstance(q, str) or not q.strip():
            raise OfflineEvalError(f"题目第 {idx} 条缺少有效 itemKey/question")
        if key in seen:
            raise OfflineEvalError(f"题目 itemKey 重复：{key}")
        seen.add(key)
        item["itemKey"] = key
        item["question"] = q.strip()
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# A 臂：纯模型直答（不检索、无 evidence、无句级校验）
# ---------------------------------------------------------------------------

async def _close_router(router: Any) -> None:
    close = getattr(router, "aclose", None)
    if close is None:
        return
    with suppress(Exception), asyncio.timeout(3.0):
        await close()


def _frame_and_history(
    question: str, frozen: Mapping[str, Any], cfg: RagConfig
) -> tuple[SemanticFrame, str, Any]:
    as_of = date.fromisoformat(str(frozen.get("asOf")))
    ctx_cfg = frozen.get("context") if isinstance(frozen.get("context"), Mapping) else {}
    topic_raw = ctx_cfg.get("topicId")
    topic_id = topic_raw if isinstance(topic_raw, int) and not isinstance(topic_raw, bool) else None
    base_frame = SemanticFrame.from_dict(ctx_cfg.get("baseFrame"))
    resolver = FrameResolver()
    effective_frame, _ = resolver.resolve_turn(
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
            fixed_rows.append({
                "user_seq": int(ft.get("userSeq") or (idx * 2 + 1)),
                "assistant_seq": int(idx * 2 + 2),
                "question": str(ft.get("question") or ""),
                "answer": str(ft.get("answer") or ""),
                "outcome": str(ft.get("outcome") or "answered"),
            })
    window = build_context_window(fixed_rows, context_turns=int(cfg.context_turns))
    return effective_frame, as_of.isoformat(), window.turns


def build_arm_a_messages(
    question: str, frozen: Mapping[str, Any], cfg: RagConfig
) -> tuple[list[dict[str, str]], dict[str, Any]]:
    frame, as_of_str, turns = _frame_and_history(question, frozen, cfg)
    parts: list[str] = []
    if turns:
        history_blocks = [
            f'<turn userSeq="{t.user_seq}"><q>{html.escape(redact_pii(t.question))}</q>'
            f"<a>{html.escape(redact_pii(t.answer))}</a></turn>"
            for t in turns
        ]
        parts.append(
            "<history>\n以下历史对话仅供理解指代：\n" + "\n".join(history_blocks) + "\n</history>"
        )
    conditions: list[str] = [f"asOf={frame.as_of or as_of_str}"]
    if frame.audience:
        conditions.append(f"对象身份={frame.audience}")
    if frame.grade is not None:
        conditions.append(f"年级={frame.grade}")
    if frame.campus:
        conditions.append(f"校区={frame.campus}")
    cond_line = f"\n参考条件：{'；'.join(conditions)}" if conditions else ""
    parts.append(f"<question>\n{html.escape(redact_pii(question))}{cond_line}\n</question>")
    frame_summary = {
        "topicId": frame.topic_id,
        "audience": frame.audience,
        "grade": frame.grade,
        "campus": frame.campus,
        "matter": frame.matter,
        "asOf": frame.as_of or as_of_str,
    }
    return [
        {"role": "system", "content": ARM_A_SYSTEM_RULES},
        {"role": "user", "content": "\n\n".join(parts)},
    ], frame_summary


def _a_citations_snapshot() -> dict[str, Any]:
    return {
        "chainMode": "baseline_unverified",
        "outcomeBasis": "direct_model_completion_no_retrieval",
        "sentenceVerification": "not_applied",
        "citationSemantics": "none",
        "evidenceApplicable": False,
        "rankKind": "not_applicable",
        "candidates": [],
        "citations": [],
    }


def _a_metrics(
    *,
    settings: Any,
    frozen: Mapping[str, Any],
    t0: float,
    stages: Mapping[str, dict[str, Any]],
    usage: Mapping[str, Any],
    first_raw_ms: int | None,
    first_sentence_ms: int | None,
    model_actual: str | None,
    model_route_name: str | None,
    model_attempts: list[dict[str, Any]],
    frame_summary: Mapping[str, Any],
    error_message: str | None = None,
) -> dict[str, Any]:
    from app.modules.experiments.constants import compute_actual_cost

    cost_amount = compute_actual_cost(
        usage.get("promptTokens"),
        usage.get("completionTokens"),
        input_price=getattr(settings, "experiment_llm_input_price_per_million", None),
        output_price=getattr(settings, "experiment_llm_output_price_per_million", None),
    )
    return {
        "stages": [stages[name] for name in STAGE_ORDER],
        "retrieval": {
            "vectorExecuted": False,
            "fulltextExecuted": False,
            "vectorCount": None,
            "fulltextCount": None,
            "rrfTopCount": None,
            "policyExcludedCount": None,
            "embeddingModelId": None,
            "embeddingSpaceMatched": None,
        },
        "rerank": {
            "executed": False, "threshold": None,
            "beforeCount": None, "keptCount": None, "modelId": None,
        },
        "verify": {
            "executed": False, "passedCount": None, "blockedCount": 0, "blockedReasons": {},
        },
        "latencyMs": max(0, int((time.monotonic() - t0) * 1000)),
        "firstTokenMs": first_sentence_ms,
        "firstSentenceMs": first_sentence_ms,
        "firstRawTokenMs": first_raw_ms,
        "usage": dict(usage),
        "cost": {
            "currency": "CNY",
            "amount": cost_amount,
            "inputUnitPrice": getattr(settings, "experiment_llm_input_price_per_million", None),
            "outputUnitPrice": getattr(settings, "experiment_llm_output_price_per_million", None),
            "priceDate": getattr(settings, "experiment_llm_price_date", None),
        },
        "modelRequested": (frozen.get("models") or {}).get("modelId")
        if isinstance(frozen.get("models"), Mapping) else None,
        "modelActual": model_actual,
        "modelRouteName": model_route_name,
        "modelAttempts": model_attempts,
        "frameEffective": dict(frame_summary),
        "clarifyRuleVersion": frozen.get("clarifyRuleVersion"),
        "corpusDrifted": None,
        "corpusDriftSnapshotId": None,
        "errorMessage": error_message,
    }


def _a_base_stages() -> dict[str, dict[str, Any]]:
    return {
        "scope": {
            "stage": "scope", "status": "not_applicable", "ms": None, "reason": "offline_arm_a"
        },
        "rewrite": {
            "stage": "rewrite", "status": "not_applicable",
            "ms": None, "reason": "offline_arm_a_direct_prompt",
        },
        "retrieve": {
            "stage": "retrieve", "status": "not_applicable",
            "ms": None, "reason": "arm_a_no_retrieval",
        },
        "rerank": {
            "stage": "rerank", "status": "not_applicable",
            "ms": None, "reason": "arm_a_no_retrieval",
        },
        "generate": {"stage": "generate", "status": "unknown", "ms": None, "reason": None},
        "verify": {
            "stage": "verify", "status": "not_applicable",
            "ms": None, "reason": "sentence_verify_only_in_f_arm",
        },
    }


async def run_arm_a_direct(
    *,
    question: str,
    frozen: Mapping[str, Any],
    settings: Any,
    router_factory: Callable[[], Any] | None = None,
    llm_transport: httpx.AsyncBaseTransport | None = None,
    cancel_event: asyncio.Event | None = None,
    request_id: str | None = None,
) -> ArmRunResult:
    """基线 A 臂：纯 DeepSeek 直接生成，无检索上下文、无 citations、仅离线运行。"""
    t0 = time.monotonic()
    stages = _a_base_stages()
    cfg = RagConfig.model_validate(frozen["configSnapshot"])
    model_cfg = frozen.get("models") if isinstance(frozen.get("models"), Mapping) else {}
    max_tokens = int(
        model_cfg.get("maxTokens") or getattr(settings, "llm_max_tokens", 2048) or 2048
    )
    req_id = request_id or f"offline-a-{uuid.uuid4().hex[:16]}"
    usage: dict[str, Any] = {"promptTokens": None, "completionTokens": None, "totalTokens": None}
    first_raw_ms: int | None = None
    first_sentence_ms: int | None = None
    model_actual: str | None = None
    model_route_name: str | None = None
    model_attempts: list[dict[str, Any]] = []

    default_frame_summary: dict[str, Any] = {
        "topicId": None, "audience": None, "grade": None,
        "campus": None, "matter": None, "asOf": str(frozen.get("asOf")),
    }

    def _failed(code: str, stages_map: dict[str, dict[str, Any]]) -> ArmRunResult:
        return ArmRunResult(
            success=False,
            outcome=None,
            visible_answer="",
            error_code=code,
            citations_snapshot=_a_citations_snapshot(),
            stage_metrics=_a_metrics(
                settings=settings, frozen=frozen, t0=t0, stages=stages_map, usage=usage,
                first_raw_ms=first_raw_ms, first_sentence_ms=first_sentence_ms,
                model_actual=model_actual, model_route_name=model_route_name,
                model_attempts=model_attempts, frame_summary=frame_summary or default_frame_summary,
                error_message=ERROR_MESSAGES.get(code, "A 臂直答失败"),
            ),
        )

    frame_summary: dict[str, Any] = dict(default_frame_summary)

    messages, frame_summary = build_arm_a_messages(question, frozen, cfg)
    model_configured = bool(model_cfg.get("modelConfigured", True))
    if not model_configured and router_factory is None:
        stages["generate"] = {
            "stage": "generate", "status": "error", "ms": 0, "reason": "llm_not_configured",
        }
        return _failed("LLM_UNAVAILABLE", stages)

    try:
        if router_factory is not None:
            router = router_factory()
        else:
            from campusqa_shared.llm.llm_router import LlmRouter

            router = LlmRouter(
                routes=[build_primary_route_config(settings)],
                connect_timeout=float(settings.llm_connect_timeout_seconds),
                read_timeout=float(settings.llm_read_timeout_seconds),
                max_retries=0,
                retry_backoff=float(settings.llm_retry_backoff_seconds),
                default_max_tokens=max_tokens,
                transport=llm_transport,
            )
    except (LlmError, ValueError, RuntimeError):
        stages["generate"] = {
            "stage": "generate", "status": "error", "ms": 0, "reason": "llm_not_configured",
        }
        return _failed("LLM_UNAVAILABLE", stages)

    buffer = SentenceBuffer()
    raw_parts: list[str] = []
    t_gen = time.monotonic()
    finish_event: Any = None
    stream_error: Exception | None = None
    cancelled = False
    try:
        async with aclosing(
            router.stream_events(
                messages=messages,
                temperature=float(cfg.temperature),
                max_tokens=max_tokens,
                request_id=req_id,
                read_timeout=float(settings.llm_read_timeout_seconds),
                allow_failover=False,
            )
        ) as stream:
            async for ev in stream:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                if ev.type is LlmStreamEventType.FINISHED:
                    finish_event = ev
                    units = buffer.flush()
                else:
                    if ev.delta and first_raw_ms is None:
                        first_raw_ms = max(0, int((time.monotonic() - t_gen) * 1000))
                    units = buffer.feed(ev.delta)
                if ev.model:
                    model_actual = str(ev.model)
                if units and first_sentence_ms is None:
                    first_sentence_ms = max(0, int((time.monotonic() - t_gen) * 1000))
                raw_parts.extend(units)
    except Exception as exc:
        stream_error = exc
    finally:
        await _close_router(router)

    gen_ms = max(0, int((time.monotonic() - t_gen) * 1000))
    if cancelled:
        stages["generate"] = {
            "stage": "generate", "status": "cancelled", "ms": gen_ms, "reason": "turn_cancelled",
        }
        return _failed("CANCELLED", stages)

    if stream_error is not None:
        stages["generate"] = {
            "stage": "generate", "status": "error", "ms": gen_ms, "reason": "llm_stream_failed",
        }
        if isinstance(stream_error, LlmError) and getattr(stream_error, "attempts", None):
            model_attempts = serialize_model_attempts(stream_error.attempts)
        return _failed("LLM_UNAVAILABLE", stages)

    stages["generate"] = {"stage": "generate", "status": "completed", "ms": gen_ms, "reason": None}
    if finish_event is not None:
        u = getattr(finish_event, "usage", None)
        if u is not None:
            usage = {
                "promptTokens": u.prompt_tokens,
                "completionTokens": u.completion_tokens,
                "totalTokens": u.total_tokens,
            }
        attempts = getattr(finish_event, "attempts", ()) or ()
        model_attempts = serialize_model_attempts(attempts)
        if not model_actual:
            for att in reversed(model_attempts):
                if att.get("ok") and att.get("model"):
                    model_actual = att.get("model")
                    model_route_name = att.get("routeName")
                    break

    text_out = "".join(raw_parts)
    if not text_out.strip():
        stages["generate"] = {
            "stage": "generate", "status": "error", "ms": gen_ms, "reason": "llm_empty_response",
        }
        return _failed("LLM_UNAVAILABLE", stages)

    return ArmRunResult(
        success=True,
        outcome="answered",
        visible_answer=text_out,
        error_code=None,
        citations_snapshot=_a_citations_snapshot(),
        stage_metrics=_a_metrics(
            settings=settings, frozen=frozen, t0=t0, stages=stages, usage=usage,
            first_raw_ms=first_raw_ms, first_sentence_ms=first_sentence_ms,
            model_actual=model_actual, model_route_name=model_route_name,
            model_attempts=model_attempts, frame_summary=frame_summary,
        ),
    )


@dataclass
class OfflineRuntimeContext:
    settings: Any
    session_factory: Any | None
    arm_runner: ExperimentArmRunner | None
    frozen: dict[str, Any]
    arm_params: dict[str, dict[str, Any]]
    run_fingerprint: str
    arms: list[str]
    blind: bool = False
    engine: Any | None = None
    router_factory: Callable[[], Any] | None = None
    llm_transport: Any | None = None

    def frozen_for_item(self, item: Mapping[str, Any]) -> dict[str, Any]:
        import copy

        frozen = copy.deepcopy(self.frozen)
        ctx = dict(frozen.get("context") or {})
        if item.get("topicId") is not None:
            ctx["topicId"] = int(item["topicId"])
        if isinstance(item.get("baseFrame"), Mapping):
            merged_bf = dict(ctx.get("baseFrame") or {})
            merged_bf.update(item["baseFrame"])
            ctx["baseFrame"] = merged_bf
        raw_turns = item.get("fixedTurns") or item.get("fixed_turns")
        if isinstance(raw_turns, list):
            turns: list[dict[str, Any]] = []
            for idx, t in enumerate(raw_turns):
                if isinstance(t, Mapping):
                    turns.append({
                        "userSeq": int(t.get("userSeq") or t.get("user_seq") or (idx * 2 + 1)),
                        "question": str(t.get("question") or ""),
                        "answer": str(t.get("answer") or ""),
                        "outcome": str(t.get("outcome") or "answered"),
                    })
            ctx["fixedTurns"] = turns
        frozen["context"] = ctx
        if item.get("asOf"):
            frozen["asOf"] = str(item["asOf"])
        return frozen

    def make_call_arm(self) -> ArmCallFn:
        async def _call(item: Mapping[str, Any], arm: str) -> ArmRunResult:
            frozen_item = self.frozen_for_item(item)
            question = str(item["question"])
            req_id = f"g5a-off-{arm.lower()}-{uuid.uuid4().hex[:12]}"
            if arm == "A":
                return await run_arm_a_direct(
                    question=question,
                    frozen=frozen_item,
                    settings=self.settings,
                    router_factory=self.router_factory,
                    llm_transport=self.llm_transport,
                    cancel_event=asyncio.Event(),
                    request_id=req_id,
                )
            if self.arm_runner is None:
                raise OfflineEvalError("B～F 离线执行缺少 ExperimentArmRunner 实例")
            return await self.arm_runner.run_one(
                question=question,
                group_code=arm,
                frozen=frozen_item,
                cancel_event=asyncio.Event(),
                request_id=req_id,
            )

        return _call


# ---------------------------------------------------------------------------
# 跨平台文件锁与 JSONL 断点读取
# ---------------------------------------------------------------------------

class OutputFileLock:
    """对 `<output>.lock` 持 OS 级排他锁（进程退出自动释放，不留死锁标志）。"""

    def __init__(self, target: Path) -> None:
        self.lock_path = Path(f"{target}.lock")
        self._fh: Any = None

    def __enter__(self) -> OutputFileLock:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.lock_path.open("a+b")
        if os.fstat(self._fh.fileno()).st_size == 0:
            self._fh.write(b"0")
            self._fh.flush()
        self._fh.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self._fh.close()
            self._fh = None
            raise OfflineEvalError(
                f"输出文件正被另一进程持有写锁，拒绝并发交叉写 JSONL：{self.lock_path}"
            ) from exc
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self._fh is not None:
            with suppress(OSError):
                self._fh.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None


def read_existing_jsonl(path: Path, *, repair_tail: bool = False) -> list[dict[str, Any]]:
    if not path.exists() or path.stat().st_size == 0:
        return []
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    lines = text.split("\n")
    ends_nl = text.endswith("\n")
    complete_lines = lines[:-1]
    tail = "" if ends_nl else lines[-1]
    rows: list[dict[str, Any]] = []
    for i, ln in enumerate(complete_lines, 1):
        if not ln.strip():
            continue
        try:
            obj = json.loads(ln)
        except json.JSONDecodeError as exc:
            raise OfflineEvalError(f"已有 runs 文件第 {i} 行损坏，拒绝静默丢弃：{exc}") from exc
        if isinstance(obj, dict):
            rows.append(obj)
    if tail.strip():
        try:
            obj = json.loads(tail)
            if isinstance(obj, dict):
                rows.append(obj)
        except json.JSONDecodeError:
            if not repair_tail:
                raise
            cut_chars = text.rfind("\n") + 1
            keep_bytes = text[:cut_chars].encode("utf-8")
            with path.open("r+b") as fb:
                fb.truncate(len(keep_bytes))
    return rows


def _safe_error_code(raw: Any) -> str | None:
    if raw is None or not str(raw).strip():
        return None
    code = _ERROR_CODE_SANITIZE_RE.sub("_", str(raw).upper()).strip("_")
    if not code:
        return None
    if not code[0].isalpha():
        code = f"E_{code}"
    return code[:80]


def _mapping_from_result(res: Any, key_camel: str, key_snake: str, default: Any) -> Any:
    if isinstance(res, Mapping):
        if key_camel in res:
            return res[key_camel]
        return res.get(key_snake, default)
    return getattr(res, key_snake, default)


def normalize_call_result(
    *,
    item: Mapping[str, Any],
    arm: str,
    result: Any,
    exception: BaseException | None,
    timed_out: bool,
    measured_ms: int,
    run_fingerprint: str,
    partial_sample: bool,
    blind_group: str | None,
    started_at: str,
    synthetic: bool = False,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    citations_snapshot: dict[str, Any] = {}
    stage_metrics: dict[str, Any] = {}
    visible_answer = ""
    citations: list[Any] = []

    if timed_out:
        status = "failed"
        error_code: str | None = "TIMEOUT"
        outcome = None
        success = False
    elif exception is not None:
        if isinstance(exception, asyncio.CancelledError):
            status = "cancelled"
        else:
            status = "failed"
        error_code = None if status == "cancelled" else _safe_error_code(
            getattr(exception, "error_code", None) or getattr(exception, "code", None)
        ) or "OFFLINE_RUN_ERROR"
        outcome = None
        success = False
    elif result is None:
        status = "failed"
        error_code = "OFFLINE_RUN_EMPTY_RESULT"
        outcome = None
        success = False
    else:
        raw_status = _mapping_from_result(result, "status", "status", None)
        raw_success = _mapping_from_result(result, "success", "success", None)
        error_code = _safe_error_code(_mapping_from_result(result, "errorCode", "error_code", None))
        if raw_status == "cancelled" or error_code == "CANCELLED":
            status = "cancelled"
        elif raw_status in ("failed", "succeeded"):
            status = str(raw_status)
        elif raw_success is not None:
            status = "succeeded" if raw_success else "failed"
        else:
            status = "succeeded"
        success = status == "succeeded"
        visible_answer = str(
            _mapping_from_result(result, "visibleAnswer", "visible_answer", "") or ""
        )
        cs = _mapping_from_result(result, "citationsSnapshot", "citations_snapshot", {})
        if isinstance(cs, Mapping):
            citations_snapshot = dict(cs)
        c_list = _mapping_from_result(result, "citations", "citations", None)
        if isinstance(c_list, list):
            citations = list(c_list)
        elif isinstance(cs.get("citations"), list):
            citations = list(cs["citations"])
        sm = _mapping_from_result(result, "stageMetrics", "stage_metrics", {})
        if isinstance(sm, Mapping):
            stage_metrics = dict(sm)
        if status == "succeeded":
            outcome = _mapping_from_result(result, "outcome", "outcome", None) or "answered"
            error_code = None
        elif status == "cancelled":
            outcome = None
            error_code = None
        else:
            outcome = None
            if error_code is None:
                error_code = "OFFLINE_RUN_FAILED"
            if error_code == "CANCELLED":
                status, success, error_code = "cancelled", False, None

    latency_ms: Any = stage_metrics.get("latencyMs") if stage_metrics else None
    if not isinstance(latency_ms, (int, float)) or isinstance(latency_ms, bool):
        latency_ms = measured_ms
    first_sentence_ms = stage_metrics.get("firstSentenceMs") if stage_metrics else None
    usage = stage_metrics.get("usage") if isinstance(stage_metrics.get("usage"), Mapping) else {}
    cost_info = stage_metrics.get("cost") if isinstance(stage_metrics.get("cost"), Mapping) else {}

    candidates = citations_snapshot.get("candidates")
    input_evidence_ids: list[str] = []
    if isinstance(candidates, list):
        kept = [c for c in candidates if isinstance(c, Mapping) and c.get("kept")]
        kept.sort(key=lambda c: (c.get("inputRank") or c.get("rank") or 10**6))
        input_evidence_ids = [
            str(c["chunkId"]) for c in kept[:5] if c.get("chunkId") is not None
        ]

    rec: dict[str, Any] = {
        "runFingerprint": run_fingerprint,
        "itemKey": str(item["itemKey"]),
        "status": status,
        "success": success,
        "outcome": outcome,
        "question": str(item.get("question") or ""),
        "visibleAnswer": visible_answer if status != "cancelled" else "",
        "citations": citations if status == "succeeded" else [],
        "citationsSnapshot": citations_snapshot,
        "inputEvidenceChunkIds": input_evidence_ids,
        "stageMetrics": stage_metrics,
        "latencyMs": latency_ms,
        "firstSentenceMs": first_sentence_ms,
        "usage": dict(usage),
        "costAmount": cost_info.get("amount"),
        "errorCode": error_code if status == "failed" else None,
        "modelRequested": stage_metrics.get("modelRequested"),
        "modelActual": stage_metrics.get("modelActual"),
        "corpusSnapshotId": None,
        "promptVersion": PROMPT_VERSION if arm != "A" else ARM_A_PROMPT_VERSION,
        "configVersionNo": None,
        "partialSample": partial_sample,
        "startedAt": started_at,
        "finishedAt": _utc_now_iso(),
        "synthetic": bool(synthetic),
    }
    if blind_group is not None:
        rec["blindGroup"] = blind_group
    else:
        rec["arm"] = arm
    meta = extra_meta or {}
    for k in ("corpusSnapshotId", "configVersionNo"):
        if meta.get(k) is not None:
            rec[k] = meta[k]
    return rec


# ---------------------------------------------------------------------------
# 离线跑批驱动（可注入 call_arm，断点续跑、超时、Semaphore 并发、立即落盘）
# ---------------------------------------------------------------------------

async def run_offline_batch(
    *,
    items: Sequence[Mapping[str, Any]],
    arms: Sequence[str],
    call_arm: ArmCallFn,
    output_path: Path | str,
    concurrency: int = DEFAULT_CONCURRENCY,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    resume: bool = False,
    retry_failed: bool = False,
    limit: int | None = None,
    seed: int = DEFAULT_SEED,
    run_fingerprint: str | None = None,
    blind_sealed: bool = False,
    blind_to_arm: Mapping[str, str] | None = None,
    extra_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    out_path = Path(output_path)
    arm_list = sorted(
        set(arms), key=lambda a: ALL_GROUP_ORDER.index(a) if a in ALL_GROUP_ORDER else 99
    )
    if not arm_list or any(a not in ALL_GROUP_ORDER for a in arm_list):
        raise OfflineEvalError(f"arms 须为 A～F 非空子集，实际 {arms}")
    if int(concurrency) < 1:
        raise OfflineEvalError("--concurrency 须 >= 1")
    if float(timeout_seconds) <= 0:
        raise OfflineEvalError("--timeout-seconds 须 > 0")
    if limit is not None and int(limit) < 1:
        raise OfflineEvalError("--limit 须 >= 1")
    if blind_sealed:
        if blind_to_arm is None:
            raise OfflineEvalError(
                "blind_sealed 模式必须提供 blind_to_arm 映射以便断点恢复且不泄露组名"
            )
        validate_sealed_offline_items(items)

    arm_to_blind = {v: k for k, v in (blind_to_arm or {}).items()}
    selected_items = list(items[: int(limit)]) if limit is not None else list(items)
    partial_sample = limit is not None
    batch_fp = run_fingerprint or compute_batch_run_fingerprint(
        arm_params={a: {} for a in arm_list},
        model_id=str((extra_meta or {}).get("modelRequested") or "") or None,
        prompt_version=PROMPT_VERSION,
        corpus_snapshot_id=str((extra_meta or {}).get("corpusSnapshotId") or "") or None,
        freeze_hash=None,
    )

    t_start_all = _utc_now_iso()
    with OutputFileLock(out_path):
        existing_rows: list[dict[str, Any]] = []
        if resume or retry_failed:
            existing_rows = read_existing_jsonl(out_path, repair_tail=True)

        last_by_key: dict[tuple[str, str, str], Mapping[str, Any]] = {}
        for row in existing_rows:
            r_key = str(row.get("itemKey") or "")
            r_arm = str(row.get("arm")) if row.get("arm") else (
                (blind_to_arm or {}).get(str(row.get("blindGroup")), "")
            )
            if r_arm:
                last_by_key[(str(row.get("runFingerprint") or ""), r_key, r_arm)] = row

        to_run: list[tuple[Mapping[str, Any], str]] = []
        skipped_succeeded = 0
        skipped_failed_kept = 0
        retried_failed = 0
        for idx, item in enumerate(selected_items):
            rotated = build_run_order(arm_list, seed=int(seed) + idx)
            for arm in rotated:
                k = (batch_fp, str(item["itemKey"]), arm)
                prev = last_by_key.get(k)
                if prev is not None and (resume or retry_failed):
                    prev_status = prev.get("status") or (
                        "succeeded" if prev.get("success") else "failed"
                    )
                    if prev_status == "succeeded":
                        skipped_succeeded += 1
                        continue
                    if not retry_failed:
                        skipped_failed_kept += 1
                        continue
                    retried_failed += 1
                to_run.append((item, arm))

        sem = asyncio.Semaphore(int(concurrency))
        write_lock = asyncio.Lock()
        active = 0
        max_active_observed = 0
        done_counter = 0
        exec_succeeded = 0
        exec_failed = 0
        exec_cancelled = 0

        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("a", encoding="utf-8", newline="\n") as out_f:
            async def _worker(item: Mapping[str, Any], arm: str) -> None:
                nonlocal active, max_active_observed, done_counter
                nonlocal exec_succeeded, exec_failed, exec_cancelled
                async with sem:
                    active += 1
                    if active > max_active_observed:
                        max_active_observed = active
                    started = _utc_now_iso()
                    t0 = time.monotonic()
                    result: Any = None
                    exc: BaseException | None = None
                    timed_out = False
                    try:
                        async with asyncio.timeout(float(timeout_seconds)):
                            result = await call_arm(item, arm)
                    except TimeoutError:
                        timed_out = True
                    except asyncio.CancelledError:
                        exc = asyncio.CancelledError()
                    except Exception as caught:  # 单题异常记失败并落盘，绝不中断整批
                        exc = caught
                    finally:
                        elapsed_ms = max(0, int((time.monotonic() - t0) * 1000))
                        active -= 1

                    rec = normalize_call_result(
                        item=item,
                        arm=arm,
                        result=result,
                        exception=exc,
                        timed_out=timed_out,
                        measured_ms=elapsed_ms,
                        run_fingerprint=batch_fp,
                        partial_sample=partial_sample,
                        blind_group=arm_to_blind.get(arm) if blind_sealed else None,
                        started_at=started,
                        synthetic=bool((extra_meta or {}).get("synthetic", False)),
                        extra_meta=extra_meta,
                    )
                    line = json.dumps(rec, ensure_ascii=False, allow_nan=False) + "\n"
                    async with write_lock:
                        out_f.write(line)
                        out_f.flush()
                        done_counter += 1
                        if rec["status"] == "succeeded":
                            exec_succeeded += 1
                        elif rec["status"] == "cancelled":
                            exec_cancelled += 1
                        else:
                            exec_failed += 1
                    if (
                        isinstance(exc, asyncio.CancelledError)
                        and asyncio.current_task().cancelling() > 0
                    ):
                        raise exc

            await asyncio.gather(*(_worker(item, arm) for item, arm in to_run))

    return {
        "outputPath": str(out_path),
        "runFingerprint": batch_fp,
        "arms": arm_list,
        "itemCountInput": len(items),
        "itemCountSelected": len(selected_items),
        "partialSample": partial_sample,
        "plannedRunCount": len(selected_items) * len(arm_list),
        "skippedSucceededCount": skipped_succeeded,
        "skippedFailedKeptCount": skipped_failed_kept,
        "retriedFailedCount": retried_failed,
        "executedCount": done_counter,
        "executedSucceededCount": exec_succeeded,
        "executedFailedCount": exec_failed,
        "executedCancelledCount": exec_cancelled,
        "concurrency": int(concurrency),
        "maxActiveObserved": max_active_observed,
        "timeoutSeconds": float(timeout_seconds),
        "blindSealed": blind_sealed,
        "startedAt": t_start_all,
        "finishedAt": _utc_now_iso(),
    }


# ---------------------------------------------------------------------------
# 导出 experiment_runs / items / ratings 对齐 JSON（kind='offline'）
# ---------------------------------------------------------------------------

def _derive_batch_status(items: Sequence[Mapping[str, Any]]) -> str:
    statuses = [str(i.get("status")) for i in items]
    if statuses and all(s == "succeeded" for s in statuses):
        return "succeeded"
    if statuses and all(s == "failed" for s in statuses):
        return "failed"
    if statuses and all(s == "cancelled" for s in statuses):
        return "cancelled"
    return "partial_failed"


def export_offline_json(
    *,
    output_json_path: Path | str,
    runs_rows: Sequence[Mapping[str, Any]],
    base_frozen: Mapping[str, Any],
    run_fingerprint: str | None = None,
    blind: bool | None = None,
    blind_to_arm: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """导出与实验三表 `kind='offline'` 对齐 JSON（每题一批，尊重 UNIQUE(run_id, group_code)）。

    字段命名与数据库列一致（snake_case），附带 `client_item_key` 供导入器对账（不入库或作注释）。
    后续导入点：由评审后的离线运维脚本在**隔离测试/评测库**用迁移账号事务写入
    `experiment_runs`（kind='offline', unlocked_at=NULL）与 `experiment_items`；
    评分由管理员经 A13 `create_rating`（POST /admin/experiments/{id}/ratings）独立提交，
    满足双人评分与仲裁守卫后调用既有 `repository.unlock_offline_run` 解封。
    本工具绝不通过在线 POST 创建 offline 批次，也不直接写库。
    """
    latest: dict[tuple[str, str], Mapping[str, Any]] = {}
    order: list[str] = []
    for r in runs_rows:
        if run_fingerprint is not None and r.get("runFingerprint") != run_fingerprint:
            continue
        arm = (
            r.get("arm") or r.get("groupCode")
            or (blind_to_arm or {}).get(str(r.get("blindGroup")))
        )
        if not arm:
            continue
        ik = str(r.get("itemKey") or "")
        if ik not in order:
            order.append(ik)
        latest[(ik, str(arm))] = r

    is_blind = bool(base_frozen.get("blind")) if blind is None else bool(blind)
    batches: list[dict[str, Any]] = []
    for ik in order:
        item_rows = [
            latest[k] for k in sorted(latest, key=lambda x: (ALL_GROUP_ORDER.index(x[1]), x[0]))
            if k[0] == ik
        ]
        if not item_rows:
            continue
        groups = [
            str(
                r.get("arm") or r.get("groupCode")
                or (blind_to_arm or {}).get(str(r.get("blindGroup")))
            )
            for r in item_rows
        ]
        question = str(item_rows[0].get("question") or "").strip()
        if not 1 <= len(question) <= 1000:
            raise OfflineEvalError(
                f"导出三表结构要求 question 长度 1～1000（itemKey={ik}），实际长度 {len(question)}"
            )
        as_of_str = str(base_frozen.get("asOf") or "")
        items_out: list[dict[str, Any]] = []
        for r in item_rows:
            st = str(r.get("status"))
            err = r.get("errorCode")
            if st == "failed" and (not err or not re.match(r"^[A-Z][A-Z0-9_]*$", str(err))):
                err = _safe_error_code(err) or "OFFLINE_RUN_FAILED"
            if st != "failed":
                err = None
            oc = r.get("outcome") if st == "succeeded" else None
            visible = str(r.get("visibleAnswer") or "")
            if st == "succeeded" and not visible.strip():
                raise OfflineEvalError(
                    f"导出明细 {ik}/{r.get('arm')} succeeded 但无正文，违反 0012 CHECK"
                )
            raw_cs = r.get("citationsSnapshot")
            cs = raw_cs if isinstance(raw_cs, Mapping) else {}
            raw_sm = r.get("stageMetrics")
            sm = raw_sm if isinstance(raw_sm, Mapping) else {}
            items_out.append({
                "group_code": str(
                    r.get("arm") or r.get("groupCode")
                    or (blind_to_arm or {}).get(str(r.get("blindGroup")))
                ),
                "status": st,
                "outcome": oc,
                "visible_answer": visible,
                "citations_snapshot": dict(cs) if cs else {},
                "stage_metrics": dict(sm) if sm else {},
                "error_code": err,
                "final_verdict": None,
                "revision": 1,
                "client_item_key": ik,
            })

        estimated = sum(1 if g == "A" else UNIT_CALLS.get(g, 1) for g in groups)
        frozen_copy = json.loads(json.dumps(dict(base_frozen), ensure_ascii=False, allow_nan=False))
        frozen_copy["blind"] = is_blind
        batches.append({
            "experiment_runs": {
                "kind": "offline",
                "status": _derive_batch_status(items_out),
                "question": question,
                "groups": sorted(set(groups)),
                "as_of": as_of_str,
                "frozen_spec": frozen_copy,
                "parent_run_id": None,
                "estimated_calls": estimated,
                "unlocked_at": None,
                "revision": 1,
            },
            "experiment_items": items_out,
            "experiment_ratings": [],
            "client_item_key": ik,
        })

    payload = {
        "schemaVersion": 1,
        "exportedAt": _utc_now_iso(),
        "kind": "offline",
        "runFingerprint": run_fingerprint,
        "batchCount": len(batches),
        "importNote": (
            "每个元素对应一题的一次 experiment_runs（UNIQUE(run_id, group_code) 每臂一行）；"
            "created_by 与 run_id 由评审后的隔离库导入器在事务内填入；"
            "金标绝不入 experiment_* 表。"
        ),
        "batches": batches,
    }
    Path(output_json_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_json_path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return payload


# ---------------------------------------------------------------------------
# 真实环境装配工厂（显式注入入口；离线单测从不调用 DB/真实模型）
# ---------------------------------------------------------------------------

async def build_real_offline_runtime(
    *,
    arms: Sequence[str],
    as_of: date,
    blind: bool = False,
    seed: int = DEFAULT_SEED,
    settings: Any | None = None,
    session_factory: Any | None = None,
    config_snapshot_override: Mapping[str, Any] | None = None,
    embedder: Any | None = None,
    reranker: Any | None = None,
    llm_transport: Any | None = None,
    router_factory: Callable[[], Any] | None = None,
    topic_id: int | None = None,
    base_frame: Mapping[str, Any] | None = None,
) -> OfflineRuntimeContext:
    from campusqa_shared.rag.model_ports import build_embedding_port, build_rerank_port

    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()

    if session_factory is None:
        from app.db.session import create_session_factory

        session_factory = create_session_factory(settings.database_url.get_secret_value())

    engine = None
    with suppress(Exception):
        engine = session_factory.kw.get("bind")

    arm_list = sorted(set(arms), key=lambda a: ALL_GROUP_ORDER.index(a))

    async with session_factory() as session:
        cfg_row = (await session.execute(text(ACTIVE_CONFIG_SQL))).mappings().one_or_none()
        if config_snapshot_override is not None:
            config = RagConfig.model_validate(dict(config_snapshot_override))
            vno = int(cfg_row["version_no"]) if cfg_row is not None else 1
        elif cfg_row is not None:
            config = RagConfig.model_validate(json.loads(str(cfg_row["config_snapshot"])))
            vno = int(cfg_row["version_no"])
        else:
            raise OfflineEvalError(
                "rag_config_versions 无激活配置快照，且未提供 --config-snapshot，拒绝猜测参数"
            )

        corpus_rows = (await session.execute(text(CORPUS_SNAPSHOT_SQL))).mappings().all()

    corpus_state = corpus_state_from_rows(corpus_rows)
    has_retrieval = any(a != "A" for a in arm_list)
    if has_retrieval and not corpus_state["ready"]:
        raise OfflineEvalError("B～F 检索臂要求已发布语料快照非空（corpus_state.ready=false）")

    embedder_obj = embedder
    reranker_obj = reranker
    if has_retrieval:
        if embedder_obj is None:
            embedder_obj = build_embedding_port(settings)
        if reranker_obj is None:
            reranker_obj = build_rerank_port(settings)

    corpus_block = build_corpus_frozen_block(
        corpus_state,
        embedder_model_id=str(getattr(embedder_obj, "model_id", "") or ""),
        embedder_dimension=EMBEDDING_DIMENSION,
    )
    frozen = build_frozen_spec(
        groups=arm_list,
        target_groups=[a for a in arm_list if a != "A"],
        as_of=as_of,
        question="G5-A 离线评测冻结批次",
        topic_id=topic_id,
        config=config,
        config_version_no=vno,
        corpus_block=corpus_block,
        models_block=None,
        settings=settings,
    )
    frozen["blind"] = bool(blind)
    frozen["runOrderSeed"] = int(seed)
    frozen["arms"] = build_offline_arm_params(arm_list, config)
    if base_frame:
        merged_bf = dict(frozen.get("context", {}).get("baseFrame") or {})
        merged_bf.update(dict(base_frame))
        frozen["context"]["baseFrame"] = merged_bf

    arm_runner = ExperimentArmRunner(
        PostgresArmSearcher(session_factory),
        settings,
        embedder=embedder_obj,
        reranker=reranker_obj,
        llm_transport=llm_transport,
        router_factory=router_factory,
    )
    arm_prompt_tag = (
        f"{PROMPT_VERSION}+{ARM_A_PROMPT_VERSION}" if "A" in arm_list and has_retrieval
        else (ARM_A_PROMPT_VERSION if "A" in arm_list else PROMPT_VERSION)
    )
    fp = compute_batch_run_fingerprint(
        arm_params=frozen["arms"],
        model_id=frozen.get("models", {}).get("modelId"),
        prompt_version=arm_prompt_tag,
        corpus_snapshot_id=corpus_block.get("snapshotId"),
        embedding_model_id=corpus_block.get("embeddingModelId"),
        freeze_hash=_canonical_hash(frozen["configSnapshot"]),
        as_of=as_of.isoformat(),
    )
    return OfflineRuntimeContext(
        settings=settings,
        session_factory=session_factory,
        arm_runner=arm_runner,
        frozen=frozen,
        arm_params=frozen["arms"],
        run_fingerprint=fp,
        arms=arm_list,
        blind=blind,
        engine=engine,
        router_factory=router_factory,
        llm_transport=llm_transport,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

TO_DB_REJECT_REASON = (
    "--to-db 未执行：经核实 repository.py 当前仅有 unlock_offline_run（评分后解封），"
    "尚无内部离线批次/明细导入方法。按约束不改线上实验 API 语义、不直接写正式统计，"
    "请使用 --export-offline-json 导出与 kind='offline' 三表对齐的 JSON，"
    "在隔离评测库由评审后的导入脚本（迁移账号）事务写入。"
)


def build_cli_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.modules.experiments.offline_eval",
        description="G5-A 离线 A～F 评测跑批执行器（隔离检索/生成，零正式会话写入）",
    )
    p.add_argument(
        "--input", required=True, help="题面 JSONL/JSON/目录（--blind-sealed 严格白名单）"
    )
    p.add_argument("--output", required=True, help="runs JSONL 输出路径（追加写、逐条 flush）")
    p.add_argument("--arms", default="A,B,C,D,E,F", help="逗号分隔臂集合，默认 A,B,C,D,E,F")
    p.add_argument(
        "--concurrency", type=int, default=DEFAULT_CONCURRENCY, help="并发上限，默认 5"
    )
    p.add_argument(
        "--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="单题超时秒数"
    )
    p.add_argument(
        "--limit", type=int, default=None, help="试跑前 N 题（自动标记 partialSample）"
    )
    p.add_argument(
        "--resume", action="store_true", help="断点续跑：跳过已完成成功项；默认不重跑失败"
    )
    p.add_argument(
        "--retry-failed", action="store_true", help="显式重跑失败/超时项（自动带 resume 语义）"
    )
    p.add_argument(
        "--seed", type=int, default=None, help="固定轮换随机种子（盲测不传则密码学随机）"
    )
    p.add_argument(
        "--as-of", default=None, help="知识库基准日期 YYYY-MM-DD（默认北京当日）"
    )
    p.add_argument(
        "--config-snapshot", help="A07 七键配置 JSON 覆盖（默认读 DB 激活快照）"
    )
    p.add_argument(
        "--blind-sealed",
        action="store_true",
        help="盲测封存跑批：题面禁 gold_*，输出用匿名 blindGroup",
    )
    p.add_argument(
        "--alias-map-out", help="仅保管人可见的 blindGroup->arm 映射文件路径"
    )
    p.add_argument("--manifest-out", help="冻结/环境清单 JSON 路径（供报告 --freeze）")
    p.add_argument(
        "--export-offline-json", help="导出与 experiment_* kind='offline' 对齐 JSON 路径"
    )
    p.add_argument(
        "--to-db", action="store_true", help="未开放：无内部离线导入仓储方法，传入即明确拒绝"
    )
    p.add_argument(
        "--synthetic", action="store_true", help="标记 synthetic=true（仅限合成测试数据）"
    )
    return p


def _load_blind_map_file(path: Path) -> dict[str, str]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    raw = data.get("blindGroupToArm") if isinstance(data, dict) else None
    mapping = raw if isinstance(raw, dict) else data
    if not isinstance(mapping, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()
    ):
        raise OfflineEvalError(f"映射文件格式非法：{path}")
    return dict(mapping)


def _save_blind_map_file(path: Path, blind_to_arm: Mapping[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "blindGroupToArm": dict(blind_to_arm),
        "armToBlindGroup": {v: k for k, v in blind_to_arm.items()},
        "notice": "仅盲测封存保管人持有；判完并授权解封前绝不发给调参人。",
        "savedAt": _utc_now_iso(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with suppress(OSError):
        path.chmod(0o600)


async def _amain(args: argparse.Namespace) -> dict[str, Any]:
    raw_arms = [s.strip() for s in str(args.arms).split(",") if s.strip()]
    if not raw_arms or any(a not in ALL_GROUP_ORDER for a in raw_arms):
        raise OfflineEvalError(f"--arms 只能是 A～F 子集（区分大小写，无空格项），实际 {args.arms}")
    arm_list = sorted(set(raw_arms), key=lambda a: ALL_GROUP_ORDER.index(a))

    items = load_offline_items(args.input, blind_sealed=args.blind_sealed)

    as_of = (
        date.fromisoformat(args.as_of)
        if args.as_of else datetime.now(BEIJING).date()
    )
    if as_of > datetime.now(BEIJING).date():
        raise OfflineEvalError(f"--as-of {as_of} 晚于北京当日，违反 as_of 约束")

    blind_to_arm: dict[str, str] | None = None
    if args.blind_sealed:
        map_path = Path(args.alias_map_out or f"{args.output}.blind-map.keep.json")
        if map_path.exists():
            blind_to_arm = _load_blind_map_file(map_path)
            if not set(arm_list) <= set(blind_to_arm.values()):
                raise OfflineEvalError(
                    f"既有映射文件 {map_path} 未覆盖本次全部臂 {arm_list}，禁止换映射续跑"
                )
            if len(set(blind_to_arm.values())) != len(blind_to_arm):
                raise OfflineEvalError("既有 blindGroup->arm 映射非一一对应，拒绝使用")
        else:
            blind_to_arm = build_offline_blind_group_map(arm_list, seed=args.seed)
            _save_blind_map_file(map_path, blind_to_arm)

    cfg_override: dict[str, Any] | None = None
    if args.config_snapshot:
        cfg_override = json.loads(Path(args.config_snapshot).read_text(encoding="utf-8-sig"))

    ctx = await build_real_offline_runtime(
        arms=arm_list,
        as_of=as_of,
        blind=bool(args.blind_sealed),
        seed=int(args.seed) if args.seed is not None else DEFAULT_SEED,
        config_snapshot_override=cfg_override,
    )
    try:
        out_path = Path(args.output)
        manifest_path = Path(args.manifest_out or f"{out_path}.manifest.json")
        run_fp = ctx.run_fingerprint
        summary = await run_offline_batch(
            items=items,
            arms=arm_list,
            call_arm=ctx.make_call_arm(),
            output_path=out_path,
            concurrency=int(args.concurrency),
            timeout_seconds=float(args.timeout_seconds),
            resume=bool(args.resume or args.retry_failed),
            retry_failed=bool(args.retry_failed),
            limit=args.limit,
            seed=int(args.seed) if args.seed is not None else DEFAULT_SEED,
            run_fingerprint=run_fp,
            blind_sealed=bool(args.blind_sealed),
            blind_to_arm=blind_to_arm,
            extra_meta={
                "corpusSnapshotId": ctx.frozen.get("corpus", {}).get("snapshotId"),
                "configVersionNo": ctx.frozen.get("configVersionNo"),
                "synthetic": bool(args.synthetic),
            },
        )
        models_block = ctx.frozen.get("models") or {}
        corpus_block = ctx.frozen.get("corpus") or {}
        manifest = {
            "runFingerprint": run_fp,
            "modelId": models_block.get("modelId"),
            "model": models_block.get("modelId"),
            "modelConfigured": models_block.get("modelConfigured"),
            "promptVersion": PROMPT_VERSION,
            "armAPromptVersion": ARM_A_PROMPT_VERSION,
            "promptSha256": _canonical_hash(ctx.frozen.get("prompt", {})),
            "corpusSnapshotId": corpus_block.get("snapshotId"),
            "embeddingModelId": corpus_block.get("embeddingModelId"),
            "configVersionNo": ctx.frozen.get("configVersionNo"),
            "configSnapshot": ctx.frozen.get("configSnapshot"),
            "configHash": _canonical_hash(ctx.frozen.get("configSnapshot")),
            "armParams": ctx.arm_params,
            "asOf": ctx.frozen.get("asOf"),
            "concurrency": int(args.concurrency),
            "timeoutSeconds": float(args.timeout_seconds),
            "arms": arm_list,
            "blindSealed": bool(args.blind_sealed),
            "faqDirectEnabled": False,
            "answerCacheEnabled": False,
            "recommendationEnabled": False,
            "partialSample": summary["partialSample"],
            "startedAt": summary["startedAt"],
            "finishedAt": summary["finishedAt"],
            "batchSummary": summary,
        }
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )

        if args.export_offline_json:
            all_rows = read_existing_jsonl(out_path)
            export_offline_json(
                output_json_path=args.export_offline_json,
                runs_rows=all_rows,
                base_frozen=ctx.frozen,
                run_fingerprint=run_fp,
                blind=bool(args.blind_sealed),
                blind_to_arm=blind_to_arm,
            )
        return summary
    finally:
        if ctx.engine is not None:
            with suppress(Exception):
                await ctx.engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            reconf(encoding="utf-8", errors="replace")
    parser = build_cli_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.to_db:
        sys.stderr.write(f"[g5a-offline] {TO_DB_REJECT_REASON}\n")
        return 2
    bad_num = (
        args.concurrency < 1
        or args.timeout_seconds <= 0
        or (args.limit is not None and args.limit < 1)
    )
    if bad_num:
        sys.stderr.write("[g5a-offline] concurrency/timeout-seconds/limit 参数须为正\n")
        return 2
    try:
        summary = asyncio.run(_amain(args))
    except (OfflineEvalError, ValueError) as exc:
        sys.stderr.write(f"[g5a-offline] 中止：{exc}\n")
        return 2
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
