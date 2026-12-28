"""重排过滤、一次 sigmoid 映射与 D-12 降级判定。"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

import httpx

from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate, RerankPort


class RerankUnavailableError(RuntimeError):
    """重排服务不可用、超时或返回结构异常。"""


class RerankDegradedFailure(RuntimeError):
    """D-12：重排配置开启但故障且无独立佐证，按技术 UNAVAILABLE 终止。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class UnavailableReranker:
    """默认重排端口：真实 bge-reranker-v2-m3 服务未接入时明确报告不可用。"""

    async def score_pairs(self, query: str, passages: Sequence[str]) -> list[float]:
        raise RerankUnavailableError("bge-reranker-v2-m3 推理服务未配置")


class HttpReranker:
    """HTTP 重排客户端：调用 TEI 风格 `/rerank` 接口并返回原始 logit 供上层一次 sigmoid。"""

    def __init__(
        self,
        *,
        base_url: str,
        model_id: str = "BAAI/bge-reranker-v2-m3",
        api_key: str | None = None,
        timeout_seconds: float = 20.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model_id = model_id
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key = (api_key or "").strip()
        self._timeout = float(timeout_seconds)
        self._client = client

    async def score_pairs(self, query: str, passages: Sequence[str]) -> list[float]:
        texts = [str(p) for p in passages]
        if not texts:
            return []
        if not self._base_url:
            raise RerankUnavailableError("重排推理服务地址未配置")
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self._timeout, follow_redirects=False, trust_env=False
        )
        try:
            response = await client.post(
                f"{self._base_url}/rerank",
                json={"query": str(query), "texts": texts},
                headers=headers,
                follow_redirects=False,
            )
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, OverflowError):
            raise RerankUnavailableError("重排推理服务调用失败或返回非 JSON") from None
        finally:
            if owns_client:
                await client.aclose()

        if not isinstance(data, list) or len(data) != len(texts):
            raise RerankUnavailableError("重排服务返回分数数量与候选不一致")

        scores: list[float | None] = [None] * len(texts)
        for pos, entry in enumerate(data):
            target_idx = pos
            raw_val: object
            if isinstance(entry, (int, float)) and not isinstance(entry, bool):
                raw_val = entry
            elif isinstance(entry, dict) and "score" in entry:
                idx = entry.get("index", pos)
                if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < len(texts)):
                    raise RerankUnavailableError("重排服务返回非法候选下标")
                target_idx = idx
                raw_val = entry["score"]
            else:
                raise RerankUnavailableError("重排服务返回结构异常")
            if scores[target_idx] is not None:
                raise RerankUnavailableError("重排服务返回重复候选下标")
            if not isinstance(raw_val, (int, float)) or isinstance(raw_val, bool):
                raise RerankUnavailableError("重排服务返回非法数值类型")
            try:
                score = float(raw_val)
            except (TypeError, ValueError, OverflowError):
                raise RerankUnavailableError("重排服务返回非法数值") from None
            if not math.isfinite(score):
                raise RerankUnavailableError("重排服务返回非有限数值")
            scores[target_idx] = score

        if any(s is None for s in scores):
            raise RerankUnavailableError("重排服务未覆盖全部候选下标")
        return [float(s) for s in scores if s is not None]


@dataclass(slots=True)
class RerankResult:
    candidates: list[EvidenceCandidate]
    ran_rerank_stage: bool
    degraded: bool
    rerank_skipped_due_to_error: bool = False
    rerank_skipped_by_config: bool = False
    degraded_reason: str | None = None
    score_source: str = "rerank_sigmoid"
    candidate_scores: dict[int, float] = field(default_factory=dict)
    candidate_logits: dict[int, float] = field(default_factory=dict)
    candidate_scores_all: dict[int, float] = field(default_factory=dict)


def _sigmoid(x: float) -> float:
    # 数值稳定的 sigmoid，避免大 logit 溢出。
    return 0.5 * (1.0 + math.tanh(x / 2.0))


_CLAUSE_NO_RE = re.compile(r"第[一二三四五六七八九十百零\d]+条")
_QUOTED_PHRASE_RE = re.compile(r"[“\"]([^”\"]{2,30})[”\"]")
_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,8}")
_STOP_TERMS = frozenset({"什么", "怎么", "如何", "哪些", "可以", "需要", "请问", "一下", "哪里"})
_QUERY_FILLER_RE = re.compile(
    r"什么时候|多长时间|多少天|多久|几天|有哪些|有什么|怎么样|怎么办|怎样算|怎么算|"
    r"怎么计算|如何计算|为什么|什么|怎么|如何|怎样|哪些|哪里|哪个|多少|几点|几号|"
    r"请问|问一下|想问|我想问|想知道|一下|可以|需要|能不能|是否|吗|呢|吧|啊|呀"
)
_TRAILING_PARTICLE_RE = re.compile(r"[是为的了吗呢吧啊呀有在要]+$")
_CJK_ONLY_RE = re.compile(r"^[\u4e00-\u9fff]+$")


def _clean_query(query: str) -> str:
    normalized = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9_]+", " ", query.lower()).strip()
    cleaned = _QUERY_FILLER_RE.sub(" ", normalized)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return _TRAILING_PARTICLE_RE.sub("", cleaned.strip()).strip()


def _short_query_phrase(query: str) -> str | None:
    """仅纯中文、去口语填充后整个剩余串为 3～16 字的短问，才走放宽路径。"""

    cleaned = _clean_query(query)
    if not _CJK_ONLY_RE.fullmatch(cleaned):
        return None
    if not 3 <= len(cleaned) <= 16 or cleaned in _STOP_TERMS:
        return None
    return cleaned


def _mixed_query_phrase(query: str) -> str | None:
    """含英文/数字对象限定（CET4、2026级等）时只允许完整串精确对齐。"""

    cleaned = _clean_query(query)
    if not cleaned or not re.search(r"[A-Za-z0-9]", cleaned):
        return None
    if not re.search(r"[A-Za-z\u4e00-\u9fff]", cleaned):
        return None
    compact = re.sub(r"\s+", "", cleaned)
    if not 3 <= len(compact) <= 32:
        return None
    return compact


def has_independent_corroboration(query: str, candidate: EvidenceCandidate) -> bool:
    """D-12 独立相关性佐证：精确条款号、引号短语，或短问/多词的关键词面命中。

    纯中文短问（如“借书期限”）经口语填充词清理后整个剩余串为 3～16 字时，要求
    该短语完整出现在候选正文；混合 ID/年级/日期（CET4、2026级等）只允许清理后
    的完整串（忽略空白）精确对齐，且含数字/英数限定的问句在完整串未对齐时不得
    回退到忽略限定的中文词项匹配，避免多词空格问法穿透到其他年级/级别。
    """

    content = candidate.content
    clauses = _CLAUSE_NO_RE.findall(query)
    if clauses and any(c in content for c in clauses):
        return True

    phrases = _QUOTED_PHRASE_RE.findall(query)
    if phrases and any(p in content for p in phrases):
        return True

    content_folded = content.lower()
    short_phrase = _short_query_phrase(query)
    if short_phrase is not None and short_phrase in content_folded:
        return True
    mixed_phrase = _mixed_query_phrase(query)
    if mixed_phrase is not None:
        content_compact = re.sub(r"\s+", "", content_folded)
        if mixed_phrase in content_compact:
            return True
    if re.search(r"[A-Za-z0-9]", _clean_query(query)):
        # 含显式数字/英数限定（含超过 32 字或纯数字等未形成 mixed_phrase 的情形）：
        # 精确条款号/引号短语/完整清理串均未对齐时，禁止退回忽略限定的中文词项集合。
        return False

    terms = {t for t in _TERM_RE.findall(query) if t not in _STOP_TERMS and len(t) >= 2}
    if len(terms) < 2:
        return False
    matched = sum(1 for t in terms if t in content_folded)
    return matched >= 2 and matched >= len(terms) // 2


async def apply_rerank(
    query: str,
    fused_candidates: Sequence[EvidenceCandidate],
    *,
    config: RagConfig,
    reranker: RerankPort,
) -> RerankResult:
    """执行配置关闭路径或 D-12 重排/降级分支；正常路径 score 只含真实映射分。"""

    top_n = config.top_k
    if not config.rerank_enabled:
        selected = []
        for cand in fused_candidates[:top_n]:
            cand.rerank_score = None
            selected.append(cand)
        return RerankResult(
            candidates=selected,
            ran_rerank_stage=False,
            degraded=True,
            rerank_skipped_by_config=True,
            score_source="fusion_only_rerank_disabled",
        )

    try:
        logits = await reranker.score_pairs(query, [c.content for c in fused_candidates])
        if len(logits) != len(fused_candidates):
            raise RerankUnavailableError("重排服务返回分数数量与候选不一致")
    except (RerankUnavailableError, TimeoutError, OSError) as exc:
        corroborated: list[EvidenceCandidate] = []
        for cand in fused_candidates:
            if has_independent_corroboration(query, cand):
                cand.rerank_score = None
                corroborated.append(cand)
        if not corroborated:
            raise RerankDegradedFailure(type(exc).__name__) from None
        return RerankResult(
            candidates=corroborated[:top_n],
            ran_rerank_stage=True,
            degraded=True,
            rerank_skipped_due_to_error=True,
            degraded_reason=type(exc).__name__,
            score_source="degraded_fusion_no_rerank_score",
        )

    scored = [
        (cand, _sigmoid(float(logit)), float(logit))
        for cand, logit in zip(fused_candidates, logits, strict=True)
    ]
    candidate_logits = {cand.chunk_id: logit for cand, _, logit in scored}
    filtered = [(c, s) for c, s, _ in scored if s >= config.rerank_threshold]
    filtered.sort(key=lambda pair: (-pair[1], pair[0].chunk_id))
    result: list[EvidenceCandidate] = []
    for cand, score in filtered[:top_n]:
        cand.rerank_score = score
        cand.rerank_logit = candidate_logits[cand.chunk_id]
        result.append(cand)
    return RerankResult(
        candidates=result,
        ran_rerank_stage=True,
        degraded=False,
        score_source="rerank_sigmoid",
        candidate_logits=candidate_logits,
        candidate_scores_all={cand.chunk_id: sig for cand, sig, _ in scored},
    )


async def apply_experiment_rerank(
    query: str,
    fused_candidates: Sequence[EvidenceCandidate],
    *,
    top_k: int,
    rerank_threshold: float,
    reranker: RerankPort,
) -> RerankResult:
    """实验臂专用重排：强制打分过滤，故障一律抛 RerankUnavailableError 不静默降级。"""

    if not fused_candidates:
        return RerankResult(
            candidates=[],
            ran_rerank_stage=False,
            degraded=False,
            score_source="rerank_sigmoid",
        )
    try:
        logits = await reranker.score_pairs(query, [c.content for c in fused_candidates])
    except (RerankUnavailableError, TimeoutError, OSError) as exc:
        raise RerankUnavailableError(type(exc).__name__) from None
    if logits is None or len(logits) != len(fused_candidates):
        raise RerankUnavailableError("重排服务返回分数数量与候选不一致")

    scored: list[tuple[EvidenceCandidate, float]] = []
    try:
        for cand, logit in zip(fused_candidates, logits, strict=True):
            if logit is None or isinstance(logit, bool) or not math.isfinite(float(logit)):
                raise RerankUnavailableError("重排分数非有限数值")
            score = _sigmoid(float(logit))
            if not math.isfinite(score):
                raise RerankUnavailableError("重排映射分非有限数值")
            scored.append((cand, score))
    except RerankUnavailableError:
        raise
    except (TypeError, ValueError) as exc:
        raise RerankUnavailableError("重排分数字段无法解析") from exc

    filtered = [(c, s) for c, s in scored if s >= rerank_threshold]
    filtered.sort(key=lambda pair: (-pair[1], pair[0].chunk_id))
    result: list[EvidenceCandidate] = []
    for cand, score in filtered[:top_k]:
        cand.rerank_score = score
        result.append(cand)
    return RerankResult(
        candidates=result,
        ran_rerank_stage=True,
        degraded=False,
        score_source="rerank_sigmoid",
        candidate_scores={cand.chunk_id: s for cand, s in scored},
    )
