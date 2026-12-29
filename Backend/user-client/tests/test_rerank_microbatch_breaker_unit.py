"""重排微批并发/截断、熔断状态机、精排池与超时解耦纯单测（0 skipped）。"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.model_ports import build_rerank_port
from campusqa_shared.rag.rerank import (
    BgeReranker,
    HttpReranker,
    RerankCircuitBreaker,
    RerankDegradedFailure,
    RerankUnavailableError,
    apply_rerank,
    clear_rerank_breaker_registry,
)


def _passage_score(text: str) -> float:
    return float(text.split(":", 1)[1])


def _candidates(count: int) -> list[EvidenceCandidate]:
    return [
        EvidenceCandidate(
            i + 1, 1, 1, "规定", None, None, None, f"第{i + 1}条 正文{i}", rrf_score=0.05
        )
        for i in range(count)
    ]


def test_bge_reranker_alias_and_param_validation() -> None:
    assert BgeReranker is HttpReranker
    for kwargs in (
        {"micro_batch_size": 0},
        {"micro_batch_size": -1},
        {"micro_batch_size": 1.5},
        {"micro_batch_size": True},
        {"max_concurrency": 0},
        {"max_concurrency": -2},
        {"max_passage_chars": -1},
        {"max_passage_chars": False},
        {"timeout_seconds": 0},
        {"timeout_seconds": -1},
    ):
        with pytest.raises(ValueError):
            HttpReranker(base_url="http://r.test", **kwargs)  # type: ignore[arg-type]
    for kwargs in ({"failure_threshold": 0}, {"failure_threshold": True}, {"open_seconds": 0}):
        with pytest.raises(ValueError):
            RerankCircuitBreaker(**kwargs)  # type: ignore[arg-type]


async def test_microbatch_split_out_of_order_and_local_index_mapping() -> None:
    passages = [f"p:{i}" for i in range(10)]
    batches: list[list[str]] = []
    completion_order: list[str] = []
    queries: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        texts = body["texts"]
        queries.append(body["query"])
        batches.append(list(texts))
        if texts[0] == passages[0]:
            await asyncio.sleep(0.09)
        elif texts[0] == passages[4]:
            await asyncio.sleep(0.03)
        else:
            await asyncio.sleep(0)
        completion_order.append(texts[0])
        rows = [
            {"index": i, "score": _passage_score(text)}
            for i, text in reversed(list(enumerate(texts)))
        ]
        return httpx.Response(200, json=rows)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rr = HttpReranker(
            base_url="http://r.test",
            client=client,
            micro_batch_size=4,
            max_concurrency=3,
            breaker=RerankCircuitBreaker(),
        )
        scores = await rr.score_pairs("原始问题", passages)

    assert [len(b) for b in batches] == [4, 4, 2]
    assert [t for batch in batches for t in batch] == passages
    assert completion_order == [passages[8], passages[4], passages[0]]
    assert scores == [float(i) for i in range(10)]
    assert set(queries) == {"原始问题"}


async def test_subbatch_index_not_interpreted_as_global_index() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["texts"]
        values = [float(t.split(":")[1]) for t in texts]
        return httpx.Response(
            200,
            json=[{"index": i, "score": values[i]} for i in reversed(range(len(texts)))],
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rr = HttpReranker(
            base_url="http://r.test",
            client=client,
            micro_batch_size=2,
            breaker=RerankCircuitBreaker(),
        )
        scores = await rr.score_pairs("q", [f"p:{i * 10}" for i in range(1, 5)])
    assert scores == [10.0, 20.0, 30.0, 40.0]


async def test_passage_truncation_and_query_untouched() -> None:
    seen: list[list[str]] = []
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body["texts"])
        queries.append(body["query"])
        return httpx.Response(200, json=[1.0 for _ in body["texts"]])

    long_passage = "前" * 300 + "后" * 200
    long_query = "问" * 400
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        default_rr = HttpReranker(
            base_url="http://r.test", client=client, breaker=RerankCircuitBreaker()
        )
        await default_rr.score_pairs(long_query, [long_passage])
        no_trunc = HttpReranker(
            base_url="http://r.test",
            client=client,
            max_passage_chars=0,
            breaker=RerankCircuitBreaker(),
        )
        await no_trunc.score_pairs(long_query, [long_passage])

    assert seen[0] == ["前" * 300]
    assert seen[1] == ["前" * 300 + "后" * 200]
    assert queries == [long_query, long_query]


async def test_max_concurrency_respected_and_external_client_not_closed() -> None:
    active = 0
    max_active = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.03)
        active -= 1
        texts = json.loads(request.content)["texts"]
        return httpx.Response(200, json=[1.0 for _ in texts])

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        rr = HttpReranker(
            base_url="http://r.test",
            client=client,
            micro_batch_size=2,
            max_concurrency=2,
            breaker=RerankCircuitBreaker(),
        )
        scores = await rr.score_pairs("q", [f"p{i}" for i in range(10)])
        assert scores == [1.0] * 10
        assert max_active == 2
        assert not client.is_closed
    finally:
        await client.aclose()


async def test_internal_client_created_and_closed_once_per_logical_call(monkeypatch) -> None:
    real_async_client = httpx.AsyncClient
    created: list[httpx.AsyncClient] = []

    def tracking_client(*args, **kwargs):
        c = real_async_client(*args, **kwargs)
        created.append(c)
        return c

    async def fake_http(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        size = float(len(body["texts"]))
        return httpx.Response(200, json=[size for _ in body["texts"]])

    monkeypatch.setattr(httpx, "AsyncClient", tracking_client)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake_http)

    rr = HttpReranker(
        base_url="http://r.test", micro_batch_size=3, breaker=RerankCircuitBreaker()
    )
    scores = await rr.score_pairs("q", [f"p{i}" for i in range(10)])
    assert scores == [3.0] * 9 + [1.0]
    assert len(created) == 1
    assert created[0].is_closed


@pytest.mark.parametrize("mode", ["timeout", "http_503", "bad_index", "bad_json"])
async def test_any_microbatch_failure_atomic_and_single_logical_breaker_failure(mode: str) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if mode == "timeout":
            raise httpx.ReadTimeout("secret-canary timeout", request=request)
        if mode == "http_503":
            return httpx.Response(503, text="password=secret-canary")
        if mode == "bad_index":
            return httpx.Response(200, json=[{"index": 99, "score": 1.0} for _ in range(3)])
        return httpx.Response(200, content=b"not-json secret-canary")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        breaker = RerankCircuitBreaker(failure_threshold=3, open_seconds=60)
        rr = HttpReranker(
            base_url="http://r.test",
            client=client,
            micro_batch_size=3,
            max_concurrency=4,
            breaker=breaker,
        )
        for expected_failures in (1, 2, 3):
            with pytest.raises(RerankUnavailableError) as ei:
                await rr.score_pairs("q", [f"p{i}" for i in range(12)])
            assert "secret-canary" not in str(ei.value)
            assert breaker.consecutive_failures == expected_failures
        assert breaker.state == "open"
        count_at_open = calls
        start = time.monotonic()
        with pytest.raises(RerankUnavailableError):
            await rr.score_pairs("q", [f"p{i}" for i in range(12)])
        assert time.monotonic() - start < 0.05
        assert calls == count_at_open


async def test_breaker_full_lifecycle_half_open_single_probe_success_and_failure() -> None:
    clock = [1000.0]
    mode = {"value": "fail"}
    http_calls = 0
    probe_gate = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        if mode["value"] == "fail":
            return httpx.Response(503)
        if mode["value"] == "slow_ok":
            mode["value"] = "probing"
            probe_gate.set()
            await asyncio.sleep(0.06)
        texts = json.loads(request.content)["texts"]
        return httpx.Response(200, json=[0.5 for _ in texts])

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        breaker = RerankCircuitBreaker(
            failure_threshold=3, open_seconds=60.0, now_func=lambda: clock[0]
        )
        rr = HttpReranker(
            base_url="http://r.test",
            client=client,
            micro_batch_size=4,
            breaker=breaker,
        )
        for _ in range(3):
            with pytest.raises(RerankUnavailableError):
                await rr.score_pairs("q", ["a", "b", "c", "d", "e"])
        assert breaker.state == "open"

        mode["value"] = "ok"
        calls_before = http_calls
        clock[0] += 59.9
        with pytest.raises(RerankUnavailableError):
            await rr.score_pairs("q", ["a"])
        assert http_calls == calls_before
        assert breaker.state == "open"

        clock[0] += 0.1
        mode["value"] = "slow_ok"
        probe_task = asyncio.create_task(rr.score_pairs("q", ["a", "b", "c", "d"]))
        await asyncio.wait_for(probe_gate.wait(), timeout=1.0)
        assert breaker.state == "half_open"
        calls_during_probe = http_calls
        others = await asyncio.gather(
            *(rr.score_pairs("q", ["x"]) for _ in range(6)), return_exceptions=True
        )
        assert all(isinstance(err, RerankUnavailableError) for err in others)
        assert http_calls == calls_during_probe
        assert await probe_task == [0.5, 0.5, 0.5, 0.5]
        assert breaker.state == "closed"
        assert breaker.consecutive_failures == 0

        mode["value"] = "fail"
        for _ in range(3):
            with pytest.raises(RerankUnavailableError):
                await rr.score_pairs("q", ["a"])
        assert breaker.state == "open"

        clock[0] += 60.0
        calls_before_probe = http_calls
        with pytest.raises(RerankUnavailableError):
            await rr.score_pairs("q", ["a"])
        assert http_calls == calls_before_probe + 1
        assert breaker.state == "open"

        clock[0] += 59.0
        with pytest.raises(RerankUnavailableError):
            await rr.score_pairs("q", ["a"])
        assert http_calls == calls_before_probe + 1

        clock[0] += 1.0
        mode["value"] = "ok"
        assert await rr.score_pairs("q", ["a"]) == [0.5]
        assert breaker.state == "closed"


async def test_breaker_concurrent_before_call_allows_exactly_one_half_open_probe() -> None:
    clock = [10.0]
    breaker = RerankCircuitBreaker(
        failure_threshold=1, open_seconds=60.0, now_func=lambda: clock[0]
    )
    await breaker.before_call()
    await breaker.record_failure()
    assert breaker.state == "open"
    with pytest.raises(RerankUnavailableError):
        await breaker.before_call()
    clock[0] += 60.0
    results = await asyncio.gather(
        *(breaker.before_call() for _ in range(20)), return_exceptions=True
    )
    assert sum(r is None for r in results) == 1
    assert breaker.state == "half_open"


async def test_shared_breaker_registry_spans_instances_by_base_url_and_model() -> None:
    clear_rerank_breaker_registry()
    try:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(503)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            rr1 = HttpReranker(base_url="http://shared.test/", model_id="m1", client=client)
            rr2 = HttpReranker(base_url="http://shared.test", model_id="m1", client=client)
            rr_other_model = HttpReranker(
                base_url="http://shared.test", model_id="m2", client=client
            )
            assert rr1.breaker is rr2.breaker
            assert rr1.breaker is not rr_other_model.breaker
            for _ in range(3):
                with pytest.raises(RerankUnavailableError):
                    await rr1.score_pairs("q", ["a"])
            calls_after_open = calls
            with pytest.raises(RerankUnavailableError):
                await rr2.score_pairs("q", ["a"])
            assert calls == calls_after_open
    finally:
        clear_rerank_breaker_registry()


class _RecordingReranker:
    def __init__(self, logits: list[float] | None = None, error: Exception | None = None) -> None:
        self.received: list[list[str]] = []
        self._logits = logits
        self._error = error

    async def score_pairs(self, query: str, passages) -> list[float]:
        self.received.append(list(passages))
        if self._error is not None:
            raise self._error
        if self._logits is not None:
            return self._logits[: len(passages)]
        return [1.0 for _ in passages]


async def test_candidate_limit_default_zero_vs_ten_and_truncated_candidates_excluded() -> None:
    fused = _candidates(20)
    default_rr = _RecordingReranker()
    res_default = await apply_rerank(
        "查询", fused, config=RagConfig(), reranker=default_rr
    )
    assert len(default_rr.received[0]) == 20
    assert res_default.candidate_scores_all is not None
    assert len(res_default.candidate_scores_all) == 20

    logits = [float(i) for i in range(20)]
    ten_rr = _RecordingReranker(logits=logits)
    res_ten = await apply_rerank(
        "查询",
        fused,
        config=RagConfig(top_k=5, rerank_threshold=0.0),
        reranker=ten_rr,
        candidate_limit=10,
    )
    assert len(ten_rr.received) == 1
    assert ten_rr.received[0] == [c.content for c in fused[:10]]
    assert set(res_ten.candidate_scores_all) == {c.chunk_id for c in fused[:10]}
    assert all(c.chunk_id <= 10 for c in res_ten.candidates)
    assert [c.chunk_id for c in res_ten.candidates] == [10, 9, 8, 7, 6]


async def test_candidate_limit_preserves_d12_corroboration_and_breaker_fast_fail_degrade() -> None:
    cands = _candidates(15)
    cands[0].content = "第五条 学籍管理规定"
    cands[11].content = "第五条 学籍管理补充规定"

    broken_default = _RecordingReranker(error=RerankUnavailableError("down"))
    degraded_default = await apply_rerank(
        "第五条", cands, config=RagConfig(), reranker=broken_default
    )
    assert degraded_default.degraded and degraded_default.rerank_skipped_due_to_error
    assert degraded_default.score_source == "degraded_fusion_no_rerank_score"
    assert {c.chunk_id for c in degraded_default.candidates} == {1, 12}

    broken_ten = _RecordingReranker(error=RerankUnavailableError("down"))
    degraded_ten = await apply_rerank(
        "第五条",
        cands,
        config=RagConfig(),
        reranker=broken_ten,
        candidate_limit=10,
    )
    assert len(broken_ten.received[0]) == 10
    assert [c.chunk_id for c in degraded_ten.candidates] == [1]

    with pytest.raises(RerankDegradedFailure):
        await apply_rerank(
            "完全无关查询XYZ",
            _candidates(5),
            config=RagConfig(),
            reranker=_RecordingReranker(error=RerankUnavailableError("down")),
        )


async def test_apply_rerank_receives_fast_fail_from_open_breaker_without_http_wait() -> None:
    clock = [50.0]
    http_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        breaker = RerankCircuitBreaker(now_func=lambda: clock[0])
        rr = HttpReranker(
            base_url="http://r.test", client=client, breaker=breaker
        )
        for _ in range(3):
            with pytest.raises(RerankUnavailableError):
                await rr.score_pairs("第五条", ["第五条 学籍管理"])
        assert breaker.state == "open"
        calls_before = http_calls

        cands = _candidates(3)
        cands[0].content = "第五条 学籍管理"
        result = await apply_rerank("第五条", cands, config=RagConfig(), reranker=rr)
        assert result.degraded and result.degraded_reason == "RerankUnavailableError"
        assert http_calls == calls_before


def test_build_rerank_port_timeout_fallback_override_and_shared_breaker() -> None:
    clear_rerank_breaker_registry()
    try:
        base = {
            "reranker_base_url": "http://127.0.0.1:8082",
            "reranker_model": "BAAI/bge-reranker-v2-m3",
            "model_service_api_key": SimpleNamespace(get_secret_value=lambda: ""),
            "model_service_timeout_seconds": 20.0,
            "model_service_insecure_hosts": "",
        }
        s_default = SimpleNamespace(**base)
        rr1 = build_rerank_port(s_default)
        rr2 = build_rerank_port(s_default)
        assert isinstance(rr1, HttpReranker) and isinstance(rr2, HttpReranker)
        assert rr1.timeout_seconds == 20.0
        assert rr1.micro_batch_size == 4
        assert rr1.max_concurrency == 2
        assert rr1.max_passage_chars == 300
        assert rr1.breaker is rr2.breaker

        s_override = SimpleNamespace(**base, rerank_timeout_seconds=8.5)
        rr_override = build_rerank_port(s_override)
        assert isinstance(rr_override, HttpReranker)
        assert rr_override.timeout_seconds == 8.5
    finally:
        clear_rerank_breaker_registry()
