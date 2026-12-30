"""重排过滤、一次 sigmoid 映射与 D-12 降级判定。"""

from __future__ import annotations

import asyncio
import math
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import httpx

from campusqa_shared.rag.bm25 import bm25_pool_scores, search_tokens
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate, RerankPort


class RerankUnavailableError(RuntimeError):
    """重排服务不可用、超时或返回结构异常。"""


class RerankDegradedFailure(RuntimeError):
    """D-12：重排配置开启但故障且无独立佐证，按技术 UNAVAILABLE 终止。"""

    def __init__(
        self,
        reason: str,
        *,
        engine_attempted: str | None = None,
        degrade_reason: str | None = None,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.engine_attempted = engine_attempted
        self.degrade_reason = degrade_reason


class UnavailableReranker:
    """默认重排端口：真实 bge-reranker-v2-m3 服务未接入时明确报告不可用。"""

    async def score_pairs(self, query: str, passages: Sequence[str]) -> list[float]:
        raise RerankUnavailableError("bge-reranker-v2-m3 推理服务未配置")


class RerankCircuitBreaker:
    """单进程异步熔断器：closed → open（冷却）→ half_open（单试探）→ closed。

    状态只在单进程内共享，多 uvicorn worker 之间不共享（生产 --workers 1 生效）。
    """

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        open_seconds: float = 60.0,
        now_func: Callable[[], float] | None = None,
        lock: asyncio.Lock | None = None,
    ) -> None:
        if (
            isinstance(failure_threshold, bool)
            or not isinstance(failure_threshold, int)
            or failure_threshold <= 0
        ):
            raise ValueError("failure_threshold 必须为正整数")
        if not math.isfinite(float(open_seconds)) or float(open_seconds) <= 0:
            raise ValueError("open_seconds 必须为有限正数")
        self.failure_threshold = failure_threshold
        self.open_seconds = float(open_seconds)
        self._now = now_func or time.monotonic
        self._lock = lock or asyncio.Lock()
        self.state = "closed"
        self.consecutive_failures = 0
        self.open_until = 0.0
        self._half_open_in_flight = False

    async def before_call(self) -> None:
        async with self._lock:
            now = float(self._now())
            if self.state == "open":
                if now < self.open_until:
                    raise RerankUnavailableError("重排熔断器冷却中，快速失败")
                self.state = "half_open"
                self._half_open_in_flight = False
            if self.state == "half_open":
                if self._half_open_in_flight:
                    raise RerankUnavailableError("重排熔断器半开试探中，快速失败")
                self._half_open_in_flight = True

    async def record_success(self) -> None:
        async with self._lock:
            if self.state == "open":
                return
            self.state = "closed"
            self.consecutive_failures = 0
            self.open_until = 0.0
            self._half_open_in_flight = False

    async def record_failure(self) -> None:
        async with self._lock:
            if self.state == "open":
                return
            if self.state == "half_open":
                self._trip_open()
                return
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.failure_threshold:
                self._trip_open()

    async def release_probe(self) -> None:
        """非服务故障中断（如调用方取消）时释放半开试探名额，不计失败。"""
        async with self._lock:
            if self.state == "half_open":
                self._half_open_in_flight = False

    def _trip_open(self) -> None:
        self.state = "open"
        self.open_until = float(self._now()) + self.open_seconds
        self._half_open_in_flight = False


_BREAKER_REGISTRY_LOCK = threading.Lock()
_BREAKER_REGISTRY: dict[tuple[str, str], RerankCircuitBreaker] = {}


def get_shared_rerank_breaker(base_url: str, model_id: str) -> RerankCircuitBreaker:
    """按 (base_url, model_id) 复用进程级熔断器；不同 worker 进程各自独立。"""
    key = ((base_url or "").strip().rstrip("/"), model_id)
    with _BREAKER_REGISTRY_LOCK:
        breaker = _BREAKER_REGISTRY.get(key)
        if breaker is None:
            breaker = RerankCircuitBreaker()
            _BREAKER_REGISTRY[key] = breaker
        return breaker


def clear_rerank_breaker_registry() -> None:
    """清空进程级熔断器注册表（供隔离测试清理共享状态）。"""
    with _BREAKER_REGISTRY_LOCK:
        _BREAKER_REGISTRY.clear()


def _parse_rerank_batch_scores(data: object, expected: int) -> list[float]:
    """校验并解析单个微批响应；entry.index 仅在该微批 0..expected-1 内解释。"""
    if not isinstance(data, list) or len(data) != expected:
        raise RerankUnavailableError("重排服务返回分数数量与候选不一致")

    scores: list[float | None] = [None] * expected
    for pos, entry in enumerate(data):
        target_idx = pos
        raw_val: object
        if isinstance(entry, (int, float)) and not isinstance(entry, bool):
            raw_val = entry
        elif isinstance(entry, dict) and "score" in entry:
            idx = entry.get("index", pos)
            if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < expected):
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


def _validate_int_param(name: str, value: int, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} 必须为不小于 {minimum} 的整数")


class HttpReranker:
    """HTTP 重排客户端：微批并发调用 `/rerank`，返回按输入顺序对齐的原始 logit。"""

    def __init__(
        self,
        *,
        base_url: str,
        model_id: str = "BAAI/bge-reranker-v2-m3",
        api_key: str | None = None,
        timeout_seconds: float = 20.0,
        client: httpx.AsyncClient | None = None,
        micro_batch_size: int = 4,
        max_concurrency: int = 2,
        max_passage_chars: int = 300,
        breaker: RerankCircuitBreaker | None = None,
    ) -> None:
        _validate_int_param("micro_batch_size", micro_batch_size, 1)
        _validate_int_param("max_concurrency", max_concurrency, 1)
        _validate_int_param("max_passage_chars", max_passage_chars, 0)
        timeout_value = float(timeout_seconds)
        if not math.isfinite(timeout_value) or timeout_value <= 0:
            raise ValueError("timeout_seconds 必须为有限正数")
        self.model_id = model_id
        self._base_url = (base_url or "").strip().rstrip("/")
        self._api_key = (api_key or "").strip()
        self._timeout = timeout_value
        self.micro_batch_size = micro_batch_size
        self.max_concurrency = max_concurrency
        self.max_passage_chars = max_passage_chars
        self._client = client
        self._breaker = (
            breaker if breaker is not None else get_shared_rerank_breaker(self._base_url, model_id)
        )

    @property
    def breaker(self) -> RerankCircuitBreaker:
        return self._breaker

    @property
    def timeout_seconds(self) -> float:
        return self._timeout

    async def score_pairs(self, query: str, passages: Sequence[str]) -> list[float]:
        raw_texts = [str(p) for p in passages]
        if not raw_texts:
            return []
        if not self._base_url:
            raise RerankUnavailableError("重排推理服务地址未配置")
        limit = self.max_passage_chars
        texts = [p[:limit] if limit > 0 else p for p in raw_texts]
        await self._breaker.before_call()
        try:
            scores = await self._score_microbatches(str(query), texts)
        except RerankUnavailableError:
            await self._breaker.record_failure()
            raise
        except (TimeoutError, OSError):
            await self._breaker.record_failure()
            raise RerankUnavailableError("重排推理服务调用超时或连接失败") from None
        except BaseException:
            await self._breaker.release_probe()
            raise
        await self._breaker.record_success()
        return scores

    async def _score_microbatches(self, query: str, texts: list[str]) -> list[float]:
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=self._timeout, follow_redirects=False, trust_env=False
        )
        semaphore = asyncio.Semaphore(self.max_concurrency)
        batches = [
            texts[start : start + self.micro_batch_size]
            for start in range(0, len(texts), self.micro_batch_size)
        ]

        async def run_batch(batch_index: int, batch: list[str]) -> tuple[int, list[float]]:
            async with semaphore:
                scores = await self._score_one_batch(client, query, batch, headers)
                return batch_index, scores

        tasks = [
            asyncio.create_task(run_batch(index, batch))
            for index, batch in enumerate(batches)
        ]
        try:
            completed = await asyncio.gather(*tasks)
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        finally:
            if owns_client:
                await client.aclose()

        completed.sort(key=lambda item: item[0])
        merged = [score for _, part in completed for score in part]
        if len(merged) != len(texts):
            raise RerankUnavailableError("重排服务返回分数数量与候选不一致")
        return merged

    async def _score_one_batch(
        self,
        client: httpx.AsyncClient,
        query: str,
        batch: list[str],
        headers: dict[str, str],
    ) -> list[float]:
        try:
            response = await client.post(
                f"{self._base_url}/rerank",
                json={"query": query, "texts": batch},
                headers=headers,
                follow_redirects=False,
            )
            response.raise_for_status()
            data = response.json()
        except (
            httpx.HTTPError,
            httpx.InvalidURL,
            TimeoutError,
            OSError,
            ValueError,
            TypeError,
            OverflowError,
        ):
            raise RerankUnavailableError("重排推理服务调用失败或返回非 JSON") from None
        return _parse_rerank_batch_scores(data, len(batch))


BgeReranker = HttpReranker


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
    score_kind: str = "sigmoid"
    score_threshold_version: str | None = None
    engine_attempted: str | None = None
    engine_used: str | None = None
    degrade_reason: str | None = None
    fusion_alpha: float | None = None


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


async def _apply_bm25_rrf(
    query: str,
    pool: list[EvidenceCandidate],
    *,
    config: RagConfig,
    reranker: RerankPort,
    bm25_alpha: float,
    score_threshold_version: str | None,
) -> RerankResult:
    version = score_threshold_version or "bm25-rrf-v1"
    if not pool:
        return RerankResult(
            candidates=[],
            ran_rerank_stage=False,
            degraded=False,
            score_source="bm25_rrf_fusion",
            score_kind="bm25_rrf",
            score_threshold_version=version,
            engine_attempted="bm25_rrf",
            engine_used="bm25_rrf",
            fusion_alpha=bm25_alpha,
        )
    bm_scores = bm25_pool_scores(query, [str(cand.content) for cand in pool])
    if not search_tokens(query) or max(bm_scores, default=0.0) <= 0.0:
        # 终审第 6 项：无词元/全零词法信号 -> 整池回退原版 bge（硬编码 sigmoid 防递归）。
        try:
            fallback = await apply_rerank(
                query,
                pool,
                config=config,
                reranker=reranker,
                candidate_limit=0,
                score_kind="sigmoid",
            )
        except RerankDegradedFailure as exc:
            raise RerankDegradedFailure(
                exc.reason,
                engine_attempted="bm25_rrf",
                degrade_reason="no_lexical_terms",
            ) from None
        fallback.engine_attempted = "bm25_rrf"
        fallback.engine_used = "bge_reranker_v2_m3"
        fallback.degrade_reason = "no_lexical_terms"
        fallback.fusion_alpha = bm25_alpha
        return fallback

    bm_max = max(bm_scores)
    rrf_scores = [float(cand.rrf_score) for cand in pool]
    rrf_max = max(rrf_scores) if rrf_scores else 0.0
    fused_values = [
        bm25_alpha * (bm_score / bm_max)
        + (1.0 - bm25_alpha) * (rrf_score / rrf_max if rrf_max > 0 else 0.0)
        for bm_score, rrf_score in zip(bm_scores, rrf_scores, strict=True)
    ]
    scored = list(zip(pool, fused_values, strict=True))
    scored.sort(key=lambda pair: (-pair[1], pair[0].chunk_id))
    selected = scored[: min(config.top_k, len(pool))]
    result: list[EvidenceCandidate] = []
    for cand, fused in selected:
        cand.rerank_score = fused
        cand.rerank_logit = None
        result.append(cand)
    return RerankResult(
        candidates=result,
        ran_rerank_stage=True,
        degraded=False,
        score_source="bm25_rrf_fusion",
        candidate_logits={},
        candidate_scores_all={
            cand.chunk_id: fused for cand, fused in zip(pool, fused_values, strict=True)
        },
        score_kind="bm25_rrf",
        score_threshold_version=version,
        engine_attempted="bm25_rrf",
        engine_used="bm25_rrf",
        fusion_alpha=bm25_alpha,
    )


async def apply_rerank(
    query: str,
    fused_candidates: Sequence[EvidenceCandidate],
    *,
    config: RagConfig,
    reranker: RerankPort,
    candidate_limit: int = 0,
    score_kind: str = "sigmoid",
    applied_score_threshold: float | None = None,
    score_threshold_version: str | None = None,
    bm25_alpha: float = 0.3,
) -> RerankResult:
    """执行配置关闭路径或 D-12 重排/降级分支；正常路径 score 只含真实映射分。

    candidate_limit 默认 0 表示不截断；>0 时仅前 N 条融合候选进入精排池并参与选优/降级。

    score_kind 默认 "sigmoid"，行为与历史版本完全一致（含 D-12 融合佐证降级）。
    score_kind="maxsim_raw" 时用于 E4 ColBERT 原始 MaxSim 分：
    - 必须在调用前显式给出有限数值 applied_score_threshold（bool/None/NaN/Inf 抛 ValueError）；
    - 绝不调用 _sigmoid，按原始分过滤 s >= applied_score_threshold 并降序取 top_k；
    - cand.rerank_score 记原始分、cand.rerank_logit=None、candidate_logits={}，
      candidate_scores_all 记全部候选原始分，score_source="colbert_maxsim"；
    - rerank_enabled=False 时仍走 fusion-only，返回的 score_kind 如实透传调用入参；
    - 打分服务异常（RerankUnavailableError/TimeoutError/OSError）或分数数量/数值异常时
      统一抛 RerankUnavailableError，不在本分支内走 D-12 兜底；由调用方（PR-4）捕获后
      将整池原子改调原版 bge sigmoid 重算并走原版 D-12 逻辑，禁止混池。

    score_kind="bm25_rrf"（#192 阶段 A）：纯本地池内 BM25 与 rrf_score 按 max 归一后
    线性融合（alpha 为 BM25 权重，默认 0.3）；不调用 _sigmoid / 不调用 reranker /
    不套用 rerankThreshold，按 (-fused, chunk_id) 取 min(top_k, len(pool)) 且保底非空；
    无有效词元或池内 BM25 全零时整池回退原版 bge sigmoid 路径（硬编码 sigmoid 防递归）。
    """
    _validate_int_param("candidate_limit", candidate_limit, 0)
    if (
        isinstance(bm25_alpha, bool)
        or not isinstance(bm25_alpha, (int, float))
        or not math.isfinite(float(bm25_alpha))
        or not 0.0 <= float(bm25_alpha) <= 1.0
    ):
        raise ValueError("bm25_alpha 必须为 [0, 1] 内有限数值")
    if score_kind not in ("sigmoid", "maxsim_raw", "bm25_rrf"):
        raise ValueError(
            f"非法 score_kind：{score_kind!r}（仅支持 sigmoid / maxsim_raw / bm25_rrf）"
        )
    if score_kind == "maxsim_raw":
        if (
            applied_score_threshold is None
            or isinstance(applied_score_threshold, bool)
            or not isinstance(applied_score_threshold, (int, float))
            or not math.isfinite(float(applied_score_threshold))
        ):
            raise ValueError(
                "maxsim_raw 必须提供有限数值 applied_score_threshold（拒绝 None/bool/NaN）"
            )
    pool = list(fused_candidates[:candidate_limit] if candidate_limit > 0 else fused_candidates)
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
            score_kind=score_kind,
            score_threshold_version=score_threshold_version,
        )

    if score_kind == "bm25_rrf":
        return await _apply_bm25_rrf(
            query,
            pool,
            config=config,
            reranker=reranker,
            bm25_alpha=float(bm25_alpha),
            score_threshold_version=score_threshold_version,
        )

    if score_kind == "maxsim_raw":
        try:
            logits = await reranker.score_pairs(query, [c.content for c in pool])
        except (RerankUnavailableError, TimeoutError, OSError):
            raise RerankUnavailableError("maxsim_raw 重排服务调用失败或超时") from None
        try:
            score_count = len(logits)
        except TypeError:
            raise RerankUnavailableError("maxsim_raw 重排服务返回非序列结果") from None
        if score_count != len(pool):
            raise RerankUnavailableError("重排服务返回分数数量与候选不一致")
        raws: list[float] = []
        for raw in logits:
            if raw is None or isinstance(raw, bool):
                raise RerankUnavailableError("maxsim_raw 返回分数非有限数值")
            try:
                val = float(raw)
            except (TypeError, ValueError, OverflowError):
                raise RerankUnavailableError("maxsim_raw 返回分数非有限数值") from None
            if not math.isfinite(val):
                raise RerankUnavailableError("maxsim_raw 返回分数非有限数值")
            raws.append(val)

        threshold = float(applied_score_threshold)
        scored = [(cand, val, val) for cand, val in zip(pool, raws, strict=True)]
        filtered = [(c, s) for c, s, _ in scored if s >= threshold]
        filtered.sort(key=lambda pair: (-pair[1], pair[0].chunk_id))
        result: list[EvidenceCandidate] = []
        for cand, score in filtered[:top_n]:
            cand.rerank_score = score
            cand.rerank_logit = None
            result.append(cand)
        return RerankResult(
            candidates=result,
            ran_rerank_stage=True,
            degraded=False,
            score_source="colbert_maxsim",
            candidate_logits={},
            candidate_scores_all={cand.chunk_id: s for cand, s, _ in scored},
            score_kind="maxsim_raw",
            score_threshold_version=score_threshold_version,
        )

    try:
        logits = await reranker.score_pairs(query, [c.content for c in pool])
        if len(logits) != len(pool):
            raise RerankUnavailableError("重排服务返回分数数量与候选不一致")
    except (RerankUnavailableError, TimeoutError, OSError) as exc:
        corroborated: list[EvidenceCandidate] = []
        for cand in pool:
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
        for cand, logit in zip(pool, logits, strict=True)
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
        score_kind=score_kind,
        score_threshold_version=score_threshold_version,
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
