"""离线 NLI shadow 客户端（切片丁 PR-1，纯客户端，不接入在线核验链路与七键配置）。"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import httpx

from campusqa_shared.rag.model_ports import validate_model_service_base_url

SHADOW_LABELS: tuple[str, ...] = ("entailment", "neutral", "contradiction")
SHADOW_SKIP_REASONS: tuple[str, ...] = (
    "timeout",
    "connect_error",
    "http_error",
    "bad_payload",
    "circuit_open",
)


class _BadPayloadError(ValueError):
    pass


def _default_encode(text: str) -> list[int]:
    return list(text)


def _default_decode(tokens: list[int]) -> str:
    return "".join(tokens)


@dataclass(frozen=True, slots=True)
class PairFit:
    premise: str
    hypothesis: str
    premiseTruncated: bool
    premiseTokens: int
    hypothesisTokens: int


def fit_pair_to_token_budget(
    premise: str,
    hypothesis: str,
    *,
    max_length: int = 514,
    special_tokens: int = 3,
    encode: Callable[[str], list[int]] | None = None,
    decode: Callable[[list[int]], str] | None = None,
) -> PairFit:
    """优先完整保留 hypothesis token 序列，仅用剩余 token 预算截断 premise。"""

    enc = encode or _default_encode
    dec = decode or _default_decode
    if max_length <= 0 or special_tokens < 0:
        raise ValueError("max_length 须为正且 special_tokens 非负")
    hyp_tokens = list(enc(str(hypothesis or "")))
    prem_tokens = list(enc(str(premise or "")))
    budget_for_premise = max(0, max_length - special_tokens - len(hyp_tokens))
    truncated = len(prem_tokens) > budget_for_premise
    kept_prem_tokens = prem_tokens[:budget_for_premise]
    return PairFit(
        premise=dec(kept_prem_tokens),
        hypothesis=str(hypothesis or ""),
        premiseTruncated=truncated,
        premiseTokens=len(kept_prem_tokens),
        hypothesisTokens=len(hyp_tokens),
    )


class ShadowNliCircuitBreaker:
    """NLI shadow 专用独立熔断器，不与重排或模型路由共享状态。"""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        cooldown_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1 or cooldown_seconds <= 0:
            raise ValueError("熔断参数非法")
        self._threshold = int(failure_threshold)
        self._cooldown = float(cooldown_seconds)
        self._clock = clock
        self._consecutive_failures = 0
        self._opened_until = 0.0

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def is_open(self) -> bool:
        return self._clock() < self._opened_until

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._opened_until = 0.0

    def record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self._threshold:
            self._opened_until = self._clock() + self._cooldown


@dataclass(frozen=True, slots=True)
class ShadowPairItem:
    label: str
    probs: dict[str, float]
    premiseIndex: int
    premiseTruncated: bool = False


@dataclass(frozen=True, slots=True)
class ShadowNliResult:
    skipped: str | None
    wouldBlock: bool = False
    supportLabel: str | None = None
    bestEvidenceIndex: int | None = None
    label: str | None = None
    pContradiction: float | None = None
    items: tuple[ShadowPairItem, ...] = field(default_factory=tuple)
    premiseTruncated: bool = False
    latencyMs: float = 0.0

    @property
    def ok(self) -> bool:
        return self.skipped is None

    @property
    def shadowSkipped(self) -> str | None:
        return self.skipped


def _parse_batch_payload(data: object, expected: int) -> list[tuple[str, dict[str, float]]]:
    if not isinstance(data, dict):
        raise _BadPayloadError("payload 非对象")
    id2label = data.get("id2label")
    if id2label is not None:
        if not isinstance(id2label, dict) or not id2label:
            raise _BadPayloadError("id2label 非字典")
        for val in id2label.values():
            if not isinstance(val, str) or val not in SHADOW_LABELS:
                raise _BadPayloadError("id2label 值必须为合法字符串标签")
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or len(raw_items) != expected:
        raise _BadPayloadError("items 数量与请求不一致")
    out: list[tuple[str, dict[str, float]]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise _BadPayloadError("item 非对象")
        label = raw.get("label")
        if not isinstance(label, str) or label not in SHADOW_LABELS:
            raise _BadPayloadError("label 须为字符串三标签之一，拒绝猜测裸下标")
        probs_raw = raw.get("probs")
        if not isinstance(probs_raw, dict):
            raise _BadPayloadError("缺少 probs")
        probs: dict[str, float] = {}
        for key in SHADOW_LABELS:
            val = probs_raw.get(key)
            if (
                isinstance(val, bool)
                or not isinstance(val, (int, float))
                or not math.isfinite(val)
                or val < 0.0
                or val > 1.0
            ):
                raise _BadPayloadError("probs 含非法概率值")
            probs[key] = float(val)
        out.append((label, probs))
    return out


class ShadowNliClient:
    """调用独立 NLI HTTP `/nli` 服务的容错客户端，任何失败归一为 skipped 不向外抛异常。"""

    def __init__(
        self,
        *,
        base_url: str,
        model_id: str = "nli-model",
        api_key: str | None = None,
        timeout_seconds: float = 0.12,
        insecure_hosts: str | None = None,
        client: httpx.AsyncClient | None = None,
        breaker: ShadowNliCircuitBreaker | None = None,
        p_contradiction_threshold: float = 0.80,
        p_entailment_threshold: float = 0.70,
        max_pair_tokens: int = 514,
        batch_size: int = 16,
        encode: Callable[[str], list[int]] | None = None,
        decode: Callable[[list[int]], str] | None = None,
    ) -> None:
        if not (0.05 <= float(timeout_seconds) <= 0.5):
            raise ValueError("timeout_seconds 须在 0.05～0.5 秒范围内")
        if not (1 <= int(batch_size) <= 16):
            raise ValueError("batch_size 须在 1～16 范围内")
        cleaned_base = validate_model_service_base_url(
            base_url, insecure_hosts, field_label="shadow_nli_base_url"
        )
        self._endpoint = (
            cleaned_base if cleaned_base.endswith("/nli") else f"{cleaned_base}/nli"
        )
        self._model_id = str(model_id)
        self._api_key = str(api_key or "").strip()
        self._timeout = float(timeout_seconds)
        self._client = client
        self.breaker = breaker or ShadowNliCircuitBreaker()
        self._p_con = float(p_contradiction_threshold)
        self._p_ent = float(p_entailment_threshold)
        self._max_pair_tokens = int(max_pair_tokens)
        self._batch_size = int(batch_size)
        self._encode = encode
        self._decode = decode

    async def _post_one_batch(
        self, batch: list[tuple[int, PairFit]]
    ) -> tuple[list[ShadowPairItem], str | None]:
        payload = {
            "modelId": self._model_id,
            "pairs": [
                {"premise": fit.premise, "hypothesis": fit.hypothesis} for _, fit in batch
            ],
        }
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        owns_client = self._client is None
        client = self._client or httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout, connect=0.05),
            follow_redirects=False,
            trust_env=False,
        )

        async def _do() -> object:
            resp = await client.post(
                self._endpoint,
                json=payload,
                headers=headers,
                follow_redirects=False,
            )
            resp.raise_for_status()
            return resp.json()

        try:
            data = await asyncio.wait_for(_do(), timeout=self._timeout)
        except (TimeoutError, httpx.TimeoutException):
            return [], "timeout"
        except httpx.ConnectError:
            return [], "connect_error"
        except httpx.HTTPStatusError:
            return [], "http_error"
        except httpx.HTTPError:
            return [], "http_error"
        except (ValueError, TypeError, KeyError, OverflowError):
            return [], "bad_payload"
        finally:
            if owns_client:
                await client.aclose()

        try:
            parsed = _parse_batch_payload(data, len(batch))
        except _BadPayloadError:
            return [], "bad_payload"
        items = [
            ShadowPairItem(
                label=label,
                probs=probs,
                premiseIndex=batch[i][0],
                premiseTruncated=batch[i][1].premiseTruncated,
            )
            for i, (label, probs) in enumerate(parsed)
        ]
        return items, None

    async def evaluate_claim(
        self, hypothesis: str, premises: Sequence[str]
    ) -> ShadowNliResult:
        started = time.perf_counter()
        premise_list = [str(p or "") for p in premises]
        if not premise_list:
            return ShadowNliResult(skipped=None, wouldBlock=False)
        if self.breaker.is_open:
            return ShadowNliResult(skipped="circuit_open")

        fitted: list[tuple[int, PairFit]] = []
        for idx, prem in enumerate(premise_list):
            fit = fit_pair_to_token_budget(
                prem,
                hypothesis,
                max_length=self._max_pair_tokens,
                encode=self._encode,
                decode=self._decode,
            )
            fitted.append((idx, fit))

        all_items: list[ShadowPairItem] = []
        for start in range(0, len(fitted), self._batch_size):
            chunk = fitted[start : start + self._batch_size]
            items, skip_reason = await self._post_one_batch(chunk)
            if skip_reason is not None:
                self.breaker.record_failure()
                return ShadowNliResult(
                    skipped=skip_reason,
                    premiseTruncated=any(f.premiseTruncated for _, f in fitted),
                    latencyMs=round((time.perf_counter() - started) * 1000.0, 3),
                )
            all_items.extend(items)

        self.breaker.record_success()
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        any_prem_trunc = any(f.premiseTruncated for _, f in fitted)
        max_con_item = max(all_items, key=lambda it: (it.probs["contradiction"], -it.premiseIndex))
        max_con = max_con_item.probs["contradiction"]
        if max_con >= self._p_con:
            best_blockers = [it for it in all_items if it.probs["contradiction"] >= self._p_con]
            best_idx = min(best_blockers, key=lambda it: it.premiseIndex).premiseIndex
            return ShadowNliResult(
                skipped=None,
                wouldBlock=True,
                supportLabel=None,
                bestEvidenceIndex=best_idx,
                label="contradiction",
                pContradiction=round(max_con, 4),
                items=tuple(all_items),
                premiseTruncated=any_prem_trunc,
                latencyMs=latency_ms,
            )
        ent_items = [it for it in all_items if it.probs["entailment"] >= self._p_ent]
        if ent_items:
            best_ent = max(ent_items, key=lambda it: (it.probs["entailment"], -it.premiseIndex))
            return ShadowNliResult(
                skipped=None,
                wouldBlock=False,
                supportLabel="entailment",
                bestEvidenceIndex=best_ent.premiseIndex,
                label="entailment",
                pContradiction=round(max_con, 4),
                items=tuple(all_items),
                premiseTruncated=any_prem_trunc,
                latencyMs=latency_ms,
            )
        return ShadowNliResult(
            skipped=None,
            wouldBlock=False,
            supportLabel="neutral",
            bestEvidenceIndex=None,
            label="neutral",
            pContradiction=round(max_con, 4),
            items=tuple(all_items),
            premiseTruncated=any_prem_trunc,
            latencyMs=latency_ms,
        )
