"""切片丁离线 PR-1：NLI shadow 客户端与离线回放脚本测试（纯 mock，零外部模型调用）。"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from campusqa_shared.rag.rerank import HttpReranker
from campusqa_shared.rag.shadow_nli import (
    SHADOW_LABELS,
    ShadowNliCircuitBreaker,
    ShadowNliClient,
    fit_pair_to_token_budget,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_replay_module():
    spec = importlib.util.spec_from_file_location(
        "shadow_nli_replay", REPO_ROOT / "scripts" / "shadow_nli_replay.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_client(handler, **kwargs) -> ShadowNliClient:
    transport = httpx.MockTransport(handler)
    async_client = httpx.AsyncClient(transport=transport)
    kwargs.setdefault("base_url", "http://127.0.0.1:8083")
    kwargs.setdefault("model_id", "mock-nli")
    kwargs.setdefault("timeout_seconds", 0.12)
    return ShadowNliClient(client=async_client, **kwargs)


def _ok_item(label: str = "contradiction", p: float = 0.95):
    probs = {"entailment": 0.02, "neutral": 0.03, "contradiction": 0.95}
    if label != "contradiction":
        probs = {k: 0.05 for k in SHADOW_LABELS}
        probs[label] = p
    else:
        probs["contradiction"] = p
    return {"label": label, "probs": probs}


@pytest.mark.asyncio
async def test_premise_hypothesis_direction_and_strict_label_mapping():
    seen: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen.append(body)
        assert request.url.path == "/nli"
        return httpx.Response(
            200,
            json={
                "modelId": "mock-nli",
                "id2label": {"0": "contradiction", "1": "entailment", "2": "neutral"},
                "items": [_ok_item("contradiction", 0.91) for _ in body["pairs"]],
            },
        )

    client = _make_client(handler)
    res = await client.evaluate_claim("学生无需提交材料", ["学生须提交材料"])
    assert res.skipped is None and res.shadowSkipped is None
    assert res.wouldBlock is True and res.label == "contradiction"
    assert res.bestEvidenceIndex == 0 and res.pContradiction == pytest.approx(0.91)
    assert seen[0]["pairs"] == [{"premise": "学生须提交材料", "hypothesis": "学生无需提交材料"}]

    for bad_item in (
        {"label": 2, "probs": {"entailment": 0.1, "neutral": 0.1, "contradiction": 0.8}},
        {"label": "2", "probs": {"entailment": 0.1, "neutral": 0.1, "contradiction": 0.8}},
        {
            "label": "CONTRADICTION",
            "probs": {"entailment": 0.1, "neutral": 0.1, "contradiction": 0.8},
        },
        {"label": "contradiction"},
        {
            "label": "contradiction",
            "probs": {"entailment": 1.4, "neutral": 0.0, "contradiction": 0.1},
        },
    ):
        async def bad_handler(request: httpx.Request, _item=bad_item) -> httpx.Response:
            return httpx.Response(200, json={"items": [_item]})

        bad_res = await _make_client(bad_handler).evaluate_claim("主张", ["证据"])
        assert bad_res.skipped == "bad_payload" and bad_res.wouldBlock is False

    async def bad_id2label_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"id2label": {"0": 0}, "items": [_ok_item()]},
        )

    bad_map = await _make_client(bad_id2label_handler).evaluate_claim("主张", ["证据"])
    assert bad_map.skipped == "bad_payload"


@pytest.mark.asyncio
async def test_neutral_and_entailment_never_block():
    async def neutral_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [_ok_item("neutral", 0.95)]})

    r_neutral = await _make_client(neutral_handler).evaluate_claim("开放", ["周三开放"])
    assert r_neutral.skipped is None and r_neutral.wouldBlock is False
    assert r_neutral.supportLabel == "neutral" and r_neutral.label == "neutral"

    async def ent_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [_ok_item("entailment", 0.92)]})

    r_ent = await _make_client(ent_handler).evaluate_claim("开放", ["周三开放"])
    assert r_ent.skipped is None and r_ent.wouldBlock is False
    assert r_ent.supportLabel == "entailment"


@pytest.mark.asyncio
async def test_timeout_connect_http_count_json_errors_all_normalized():
    async def slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return httpx.Response(200, json={"items": [_ok_item()]})

    r_timeout = await _make_client(
        slow_handler, timeout_seconds=0.05
    ).evaluate_claim("h", ["p"])
    assert r_timeout.skipped == "timeout" and r_timeout.wouldBlock is False

    async def conn_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    r_conn = await _make_client(conn_handler).evaluate_claim("h", ["p"])
    assert r_conn.skipped == "connect_error"

    async def http500_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    r_503 = await _make_client(http500_handler).evaluate_claim("h", ["p"])
    assert r_503.skipped == "http_error"

    async def bad_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{not-json")

    r_json = await _make_client(bad_json_handler).evaluate_claim("h", ["p"])
    assert r_json.skipped == "bad_payload"

    async def count_mismatch_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [_ok_item()]})

    r_len = await _make_client(count_mismatch_handler).evaluate_claim("h", ["p1", "p2"])
    assert r_len.skipped == "bad_payload"


@pytest.mark.asyncio
async def test_shadow_circuit_breaker_isolated_from_reranker():
    calls = {"nli": 0, "rerank": 0}
    now = [100.0]

    async def nli_fail(request: httpx.Request) -> httpx.Response:
        calls["nli"] += 1
        return httpx.Response(500, text="down")

    async def rerank_ok(request: httpx.Request) -> httpx.Response:
        calls["rerank"] += 1
        return httpx.Response(200, json=[0.5])

    breaker = ShadowNliCircuitBreaker(
        failure_threshold=2, cooldown_seconds=30.0, clock=lambda: now[0]
    )
    nli_client = _make_client(nli_fail, breaker=breaker)
    assert (await nli_client.evaluate_claim("h", ["p"])).skipped == "http_error"
    assert (await nli_client.evaluate_claim("h", ["p"])).skipped == "http_error"
    assert (await nli_client.evaluate_claim("h", ["p"])).skipped == "circuit_open"
    assert calls["nli"] == 2

    reranker = HttpReranker(
        base_url="http://127.0.0.1:8082",
        client=httpx.AsyncClient(transport=httpx.MockTransport(rerank_ok)),
    )
    scores = await reranker.score_pairs("问题", ["段落"])
    assert scores == [0.5] and calls["rerank"] == 1

    now[0] += 31.0
    assert (await nli_client.evaluate_claim("h", ["p"])).skipped == "http_error"
    assert calls["nli"] == 3


@pytest.mark.asyncio
async def test_base_url_whitelist_and_no_embedded_credentials():
    with pytest.raises(ValueError):
        ShadowNliClient(base_url="http://evil-untrusted.example.com:8083")
    with pytest.raises(ValueError):
        ShadowNliClient(base_url="http://user:pass@127.0.0.1:8083")

    paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"items": [_ok_item("neutral", 0.8)]})

    client = _make_client(handler, base_url="http://127.0.0.1:8083/nli")
    await client.evaluate_claim("h", ["p"])
    assert paths == ["/nli"]


@pytest.mark.asyncio
async def test_token_budget_keeps_hypothesis_whole_and_truncates_premise():
    alphabet = [chr(0x4E00 + i) for i in range(200)]
    stoi = {ch: i for i, ch in enumerate(alphabet)}
    itos = {i: ch for ch, i in stoi.items()}

    def encode(text: str) -> list[int]:
        return [stoi.get(ch, 199) for ch in text]

    def decode(ids: list[int]) -> str:
        return "".join(itos.get(i, "?") for i in ids)

    hyp = "心理中心周三晚间是否开放咨询窗口"
    premise = "根据学生心理咨询中心最新安排与节假日调休通知，晚间咨询在每周三开放预约。" * 3
    fit = fit_pair_to_token_budget(
        premise, hyp, max_length=30, special_tokens=3, encode=encode, decode=decode
    )
    assert fit.hypothesis == hyp
    assert encode(fit.hypothesis) == encode(hyp)[-len(encode(fit.hypothesis)):]
    assert len(encode(fit.premise)) == 30 - 3 - len(encode(hyp))
    assert fit.premiseTruncated is True

    seen_bodies: list[dict] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        return httpx.Response(200, json={"items": [_ok_item("neutral", 0.9)]})

    client = _make_client(handler, max_pair_tokens=30, encode=encode, decode=decode)
    res = await client.evaluate_claim(hyp, [premise])
    assert res.skipped is None and res.premiseTruncated is True
    assert seen_bodies[0]["pairs"][0]["hypothesis"] == hyp


@pytest.mark.asyncio
async def test_replay_upstream_blocked_and_premise_modes_and_wilson_ci():
    replay = _load_replay_module()
    calls: list[list[tuple[str, str]]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append([(p["premise"], p["hypothesis"]) for p in body["pairs"]])
        n = len(body["pairs"])
        return httpx.Response(200, json={"items": [_ok_item("contradiction", 0.92)] * n})

    cases = [
        {
            "caseId": "up-blocked",
            "claim": "任何人无需申请均可办理",
            "premises": ["学生须提交申请方可办理"],
            "upstreamOk": False,
            "groundTruth": "contradiction",
        },
        {
            "caseId": "up-ok-contra",
            "claim": "心理中心周一开放",
            "premises": ["心理中心周三开放。心理中心周末闭馆。"],
            "upstreamOk": True,
            "groundTruth": "contradiction",
        },
        {
            "caseId": "up-ok-para",
            "claim": "学生应按时到课",
            "premises": ["学生须按时上课"],
            "upstreamOk": True,
            "groundTruth": "paraphrase",
        },
    ]

    # stub NLI client returning contradiction on every pair via real client transport
    # handler returns contradiction for all pairs -> paraphrase case becomes FP if NLI used
    # use handler controlled by flag to test false positive rate honestly
    async def selective_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append([(p["premise"], p["hypothesis"]) for p in body["pairs"]])
        items = [
            _ok_item("contradiction", 0.92)
            if "心理中心" in p["premise"]
            else _ok_item("entailment", 0.9)
            for p in body["pairs"]
        ]
        return httpx.Response(200, json={"items": items})

    client2 = _make_client(selective_handler)
    full = await replay.replay_cases(
        cases, client=client2, premise_mode="full_chunk", dry_run=False
    )
    assert full["upstreamBlockedCount"] == 1
    assert full["upstreamOkCount"] == 2
    assert full["nliSkippedCount"] == 0 and full["dryRun"] is False
    assert full["confusion"]["tp"] == 1 and full["confusion"]["fp"] == 0
    assert full["falsePositiveRate"] == 0.0 and full["falsePositiveWilson95"]["high"] < 1.0
    n_calls_after_full = len(calls)

    sent = await replay.replay_cases(cases, client=client2, premise_mode="sentence", dry_run=False)
    assert len(calls) > n_calls_after_full
    assert sent["premiseMode"] == "sentence"
    sent_pairs = [pair for batch in calls[n_calls_after_full:] for pair in batch]
    assert any(p == "心理中心周三开放。" for p, _ in sent_pairs)
    assert all("心理中心周三开放。心理中心周末闭馆。" != p for p, _ in sent_pairs)

    with pytest.raises(ValueError):
        await replay.replay_cases(cases, client=client2, premise_mode="bad-mode")

    dry = await replay.replay_cases(cases, client=None, premise_mode="full_chunk", dry_run=True)
    assert dry["nliSkipped"] is True and dry["nliSkippedCount"] == 2
    assert "falsePositiveWilson95" in dry and "high" in dry["falsePositiveWilson95"]

    high_1_100 = replay.wilson_95_interval(1, 100)["high"]
    assert 0.05 < high_1_100 < 0.06
    assert 0.012 < replay.wilson_95_interval(0, 300)["high"] < 0.013
    assert replay.wilson_95_interval(0, 400)["high"] < 0.01
    assert replay.wilson_95_interval(0, 0)["high"] is None
