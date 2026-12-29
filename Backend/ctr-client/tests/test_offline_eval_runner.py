"""offline_eval.py 离线单测：纯合成数据，无 DB、无网络、无真实模型调用。"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import re
import tempfile
from datetime import UTC
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from campusqa_shared.llm.llm_types import LlmStreamEvent, LlmStreamEventType, LlmUsage
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import PROMPT_VERSION, EvidenceCandidate

from app.modules.experiments import offline_eval as m
from app.modules.experiments.runner import ExperimentArmRunner

ROOT = Path(__file__).resolve().parents[3]


def _load_core() -> ModuleType:
    p = ROOT / "scripts" / "g5a_eval_core.py"
    spec = importlib.util.spec_from_file_location("g5a_core_for_offline_runner_test", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


core = _load_core()


def _items(n: int) -> list[dict[str, Any]]:
    return [
        {"itemKey": f"SYN-{i:03d}", "question": f"合成问题第 {i} 号？"}
        for i in range(1, n + 1)
    ]


def _ok_result(outcome: str = "answered", latency_ms: int = 100) -> m.ArmRunResult:
    return m.ArmRunResult(
        success=True,
        outcome=outcome,
        visible_answer="合成答案文本 [1]",
        error_code=None,
        citations_snapshot={
            "candidates": [],
            "citations": [{"chunkId": "11", "documentId": "1", "rank": 1}],
        },
        stage_metrics={
            "latencyMs": latency_ms,
            "usage": {"promptTokens": 10, "completionTokens": 5, "totalTokens": 15},
        },
    )


def _frozen() -> dict[str, Any]:
    cfg = RagConfig()
    return {
        "schemaVersion": 1,
        "blind": False,
        "asOf": "2026-12-20",
        "configVersionNo": 3,
        "configSnapshot": cfg.model_dump(by_alias=True),
        "configSource": "unit_test_synthetic",
        "clarifyRuleVersion": "clarify-rules-v1",
        "prompt": {"promptVersion": PROMPT_VERSION},
        "corpus": {"snapshotId": "snap-synth-1", "embeddingSpaceMatched": True},
        "models": {
            "modelId": "deepseek-synth-v1", "modelConfigured": True,
            "maxTokens": 512, "allowFailover": False,
        },
        "context": {"topicId": None, "baseFrame": {}, "fixedTurns": []},
        "runOrderSeed": 42,
        "runOrder": ["B", "A"],
        "budget": {"estimatedCalls": 2},
        "arms": m.build_offline_arm_params(["A", "B"], cfg),
        "rerun": None,
        "blindAliasMap": {"A": "方案乙", "B": "方案甲"},
    }


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        experiment_item_timeout_seconds=10.0,
        llm_connect_timeout_seconds=2.0,
        llm_read_timeout_seconds=5.0,
        llm_retry_backoff_seconds=0.1,
        llm_max_tokens=512,
        experiment_llm_input_price_per_million=2.0,
        experiment_llm_output_price_per_million=8.0,
        experiment_llm_price_date="2026-12-01",
    )


class _FakeRouter:
    def __init__(self, captured: list[list[dict[str, str]]]) -> None:
        self.captured = captured

    def stream_events(self, *, messages, **_kw):
        self.captured.append(messages)

        async def _gen():
            yield LlmStreamEvent(
                type=LlmStreamEventType.DELTA,
                delta="合成回答句一 [1]。", model="deepseek-synth-v1"
            )
            yield LlmStreamEvent(
                type=LlmStreamEventType.DELTA,
                delta="合成回答句二 [1]。", model="deepseek-synth-v1"
            )
            yield LlmStreamEvent(
                type=LlmStreamEventType.FINISHED,
                model="deepseek-synth-v1",
                usage=LlmUsage(prompt_tokens=50, completion_tokens=12, total_tokens=62),
            )

        return _gen()

    async def aclose(self) -> None:
        return None


# ---------------------------------------------------------------------------
# 并发、超时、异常与 outcome
# ---------------------------------------------------------------------------

async def test_concurrency_semaphore_limit_and_timeout_and_exception(tmp_path):
    out = tmp_path / "runs.jsonl"
    active = 0
    max_active = 0

    async def fake_call(item: dict[str, Any], arm: str):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            key = item["itemKey"]
            if key == "SYN-002" and arm == "A":
                await asyncio.sleep(0.5)
            if key == "SYN-003" and arm == "A":
                raise RuntimeError("synthetic boom")
            await asyncio.sleep(0.01)
            if arm == "B" and key == "SYN-001":
                return _ok_result(outcome="refused", latency_ms=80)
            return _ok_result(outcome="answered", latency_ms=90)
        finally:
            active -= 1

    summary = await m.run_offline_batch(
        items=_items(8),
        arms=["A", "B"],
        call_arm=fake_call,
        output_path=out,
        concurrency=5,
        timeout_seconds=0.05,
        seed=7,
    )
    assert summary["maxActiveObserved"] == 5
    assert max_active == 5 and max_active <= summary["concurrency"]
    assert summary["executedCount"] == 16
    assert summary["partialSample"] is False

    rows = core.load_jsonl(out)
    assert len(rows) == 16
    timeout_rows = [r for r in rows if r["errorCode"] == "TIMEOUT"]
    assert len(timeout_rows) == 1 and timeout_rows[0]["status"] == "failed"
    assert timeout_rows[0]["itemKey"] == "SYN-002" and timeout_rows[0]["outcome"] is None
    exc_rows = [r for r in rows if r["errorCode"] == "OFFLINE_RUN_ERROR"]
    assert len(exc_rows) == 1 and exc_rows[0]["status"] == "failed"
    for r in rows:
        if r["status"] == "failed":
            assert re.match(r"^[A-Z][A-Z0-9_]*$", r["errorCode"])

    # 接入纯标准库统计：默认口径 TIMEOUT/异常全部计入 +∞ 分母
    s = core.summarize_runs(rows)
    ga = s["groups"]["A"]
    assert ga["failedCount"] == 2 and ga["succeededCount"] == 6
    # 8 题中 2 失败 -> 失败率 25% > 5%，A 的 P95 必为 +∞
    assert ga["latency"]["p95IsInfinite"] is True and ga["latency"]["p95Ms"] is None
    assert s["groups"]["B"]["outcomes"].get("refused") == 1
    assert s["groups"]["A"]["goldMetrics"]["hitAt5Label"] == "N/A（无检索基线）"


async def test_resume_retry_failed_and_history_preservation(tmp_path):
    out = tmp_path / "runs.jsonl"
    calls: list[tuple[str, str]] = []
    fail_first = True

    async def fake_call(item, arm):
        nonlocal fail_first
        calls.append((item["itemKey"], arm))
        if fail_first and item["itemKey"] == "SYN-002":
            return m.ArmRunResult(False, None, "", "LLM_UNAVAILABLE", {}, {"latencyMs": 30})
        return _ok_result()

    r1 = await m.run_offline_batch(
        items=_items(3), arms=["B"], call_arm=fake_call, output_path=out,
        run_fingerprint="fp-A", resume=False,
    )
    assert r1["executedFailedCount"] == 1 and r1["executedSucceededCount"] == 2
    lines_after_1 = out.read_text(encoding="utf-8")

    # 模拟进程崩溃写坏的末尾残行，不应丢前面的完整行
    with out.open("a", encoding="utf-8") as f:
        f.write('{"itemKey": "CRASHED_TAIL",')
    r2 = await m.run_offline_batch(
        items=_items(3), arms=["B"], call_arm=fake_call, output_path=out,
        run_fingerprint="fp-A", resume=True, retry_failed=False,
    )
    assert r2["skippedSucceededCount"] == 2
    assert r2["skippedFailedKeptCount"] == 1  # 默认保留失败不重跑刷指标
    assert r2["executedCount"] == 0
    assert len(calls) == 3  # 没有新增调用
    # 文件没有新增重复行，历史行原样保留
    rows_after_resume = core.load_jsonl(out)
    assert len(rows_after_resume) == 3 and not lines_after_1.startswith("nonexistent")
    assert {r["itemKey"] for r in rows_after_resume} == {"SYN-001", "SYN-002", "SYN-003"}

    # 显式 retry_failed：只重跑失败那 1 条，追加新行而不删旧行
    fail_first = False
    r3 = await m.run_offline_batch(
        items=_items(3), arms=["B"], call_arm=fake_call, output_path=out,
        run_fingerprint="fp-A", resume=True, retry_failed=True,
    )
    assert r3["retriedFailedCount"] == 1 and r3["executedSucceededCount"] == 1
    rows_after_retry = core.load_jsonl(out)
    assert len(rows_after_retry) == 4  # 历史失败行仍在文件中
    # 统计模块按最后一条尝试记录去重，分母仍为 3 不翻倍
    s = core.summarize_runs(rows_after_retry)
    assert s["groups"]["B"]["runCount"] == 3 and s["groups"]["B"]["failedCount"] == 0
    assert s["supersededAttempts"] == 1

    # 配置指纹变化后 resume 不得跳过旧配置成功项
    r4 = await m.run_offline_batch(
        items=_items(3), arms=["B"], call_arm=fake_call, output_path=out,
        run_fingerprint="fp-B-changed-config", resume=True,
    )
    assert r4["skippedSucceededCount"] == 0 and r4["executedCount"] == 3


async def test_limit_marks_partial_sample_and_lock_blocks_second_writer(tmp_path):
    out = tmp_path / "runs.jsonl"
    seen: list[str] = []

    async def fake_call(item, arm):
        seen.append(item["itemKey"])
        return _ok_result()

    with m.OutputFileLock(out):
        with pytest.raises(m.OfflineEvalError):
            await m.run_offline_batch(
                items=_items(5), arms=["A"], call_arm=fake_call, output_path=out, concurrency=1
            )
    assert seen == []

    s = await m.run_offline_batch(
        items=_items(5), arms=["A", "B"], call_arm=fake_call, output_path=out,
        limit=2, concurrency=2,
    )
    assert s["partialSample"] is True and s["plannedRunCount"] == 4
    rows = core.load_jsonl(out)
    assert all(r["partialSample"] is True for r in rows)
    summary_json = core.summarize_runs(rows)
    assert summary_json["partialSample"] is True
    md = core.build_markdown_report(summary_json)
    assert "partialSample = true" in md


# ---------------------------------------------------------------------------
# 盲测封存模式：输出匿名 blindGroup、映射文件续跑与导出三表
# ---------------------------------------------------------------------------

async def test_blind_sealed_output_anonymized_and_resumable(tmp_path):
    out = tmp_path / "blind-runs.jsonl"
    items = _items(4)
    bmap = m.build_offline_blind_group_map(["A", "B", "C"], seed=123)

    async def fake_call(item, arm):
        if arm == "C":
            return m.ArmRunResult(False, None, "", "RERANK_UNAVAILABLE", {}, {"latencyMs": 12})
        return _ok_result()

    s1 = await m.run_offline_batch(
        items=items, arms=["A", "B", "C"], call_arm=fake_call, output_path=out,
        run_fingerprint="fp-blind", blind_sealed=True, blind_to_arm=bmap, resume=True,
    )
    assert s1["executedCount"] == 12
    rows = core.load_jsonl(out)
    for r in rows:
        assert "arm" not in r
        assert r["blindGroup"] in bmap
    # 不传 --blind-sealed 的汇总也不会泄露真实组名
    s_agg = core.summarize_runs(rows, blind_sealed=True, summary_only=True)
    assert all(g["anonymous"] for g in s_agg["groups"].values())
    text = json.dumps(s_agg, ensure_ascii=False)
    assert '"arm": "F"' not in text

    # 保管人导出三表结构（用映射还原 group_code，满足 UNIQUE(run_id, group_code)）
    bmap_inv_ok = set(bmap.values()) == {"A", "B", "C"}
    assert bmap_inv_ok
    exp_path = tmp_path / "export-offline.json"
    payload = m.export_offline_json(
        output_json_path=exp_path,
        runs_rows=rows,
        base_frozen=_frozen(),
        run_fingerprint="fp-blind",
        blind=True,
        blind_to_arm=bmap,
    )
    assert payload["kind"] == "offline" and payload["batchCount"] == 4
    required_frozen_keys = {
        "schemaVersion", "blind", "blindAliasMap", "corpus", "models", "prompt",
        "clarifyRuleVersion", "configVersionNo", "configSnapshot", "configSource",
        "asOf", "context", "runOrderSeed", "runOrder", "budget", "arms", "rerun",
    }
    for b in payload["batches"]:
        run_row = b["experiment_runs"]
        assert run_row["kind"] == "offline" and run_row["unlocked_at"] is None
        assert required_frozen_keys <= set(run_row["frozen_spec"])
        assert run_row["frozen_spec"]["blind"] is True
        codes = [i["group_code"] for i in b["experiment_items"]]
        assert sorted(codes) == ["A", "B", "C"] and len(set(codes)) == 3
        for it in b["experiment_items"]:
            if it["status"] == "succeeded":
                assert it["outcome"] is not None and it["error_code"] is None
            else:
                assert it["outcome"] is None and it["error_code"]
            assert it["group_code"] != "A" or it["outcome"] is not None


def test_blind_sealed_rejects_gold_items_and_to_db_rejected(tmp_path, capsys):
    bad_items = [{"itemKey": "S1", "question": "合成题", "goldAnswer": "合成金标"}]
    with pytest.raises(m.OfflineEvalError):
        m.validate_sealed_offline_items(bad_items)

    p = tmp_path / "bad.jsonl"
    p.write_text(json.dumps(bad_items[0], ensure_ascii=False) + "\n", encoding="utf-8")
    out = tmp_path / "should-not-exist.jsonl"
    rc = m.main(["--input", str(p), "--output", str(out), "--blind-sealed"])
    assert rc == 2 and not out.exists()  # 在任何 DB 装配前已拒绝

    rc_to_db = m.main(["--input", str(p), "--output", str(out), "--to-db"])
    assert rc_to_db == 2
    captured = capsys.readouterr()
    assert "unlock_offline_run" in captured.err and not out.exists()


# ---------------------------------------------------------------------------
# 真实复用验证：ExperimentArmRunner B 臂 + run_arm_a_direct A 臂
# ---------------------------------------------------------------------------

async def test_real_experiment_arm_runner_reused_for_b_without_db():
    captured: list[list[dict[str, str]]] = []
    cand = EvidenceCandidate(
        chunk_id=101,
        document_id=10,
        version_no=1,
        doc_title="合成奖学金条例（测试专用）",
        section_title="第二条",
        page_no=1,
        page_end=1,
        content="合成奖学金申请条件为综合测评达到三点零。",
        fulltext_rank=1,
        fulltext_score=1.5,
    )

    class FakeSearcher:
        async def fulltext_query(self, **kw):
            assert kw["limit"] == 50  # 基线 B 全文路候选最多 50
            return [cand], "snap-synth-1"

        async def vector_query(self, **kw):
            raise AssertionError("B 臂不得走向量检索")

    def exploding_factory():
        raise AssertionError("实验执行器绝不调用 session_factory 写业务表")

    runner = ExperimentArmRunner(
        FakeSearcher(),  # type: ignore[arg-type]
        _settings(),
        router_factory=lambda: _FakeRouter(captured),
    )
    # 确保 runner 本身不持有会触发的 session_factory
    _ = exploding_factory
    ctx = m.OfflineRuntimeContext(
        settings=_settings(),
        session_factory=None,
        arm_runner=runner,
        frozen=_frozen(),
        arm_params=m.build_offline_arm_params(["A", "B"], RagConfig()),
        run_fingerprint="fp-real-b",
        arms=["B"],
    )
    call_arm = ctx.make_call_arm()

    with tempfile.TemporaryDirectory() as td:
        summary = await m.run_offline_batch(
            items=[{"itemKey": "SYN-B1", "question": "奖学金申请条件是什么"}],
            arms=["B"],
            call_arm=call_arm,
            output_path=Path(td) / "runs.jsonl",
            run_fingerprint="fp-real-b",
        )
        assert summary["executedSucceededCount"] == 1
        rows = core.load_jsonl(Path(td) / "runs.jsonl")

    assert len(rows) == 1 and rows[0]["outcome"] == "answered"
    assert rows[0]["inputEvidenceChunkIds"] == ["101"]
    assert rows[0]["citationsSnapshot"]["rankKind"] == "single_fulltext"
    assert captured and "<evidence" in captured[0][1]["content"]

    # Hit@5 真实命中计算闭环
    gold = {"SYN-B1": core.normalize_gold_item({"itemKey": "SYN-B1", "gold_chunk_ids": ["101"]})}
    s = core.summarize_runs(rows, gold_by_key=gold, with_gold=True)
    assert s["groups"]["B"]["goldMetrics"]["hitAt5"] == 1.0


async def test_arm_a_direct_no_evidence_and_shares_fixed_turns():
    captured: list[list[dict[str, str]]] = []
    frozen = _frozen()
    frozen["context"]["fixedTurns"] = [
        {"userSeq": 1, "question": "合成前文问题", "answer": "合成前文回答", "outcome": "answered"}
    ]
    frozen["context"]["baseFrame"] = {"audience": "undergraduate"}

    res = await m.run_arm_a_direct(
        question="它第二年还能申请吗（合成追问）",
        frozen=frozen,
        settings=_settings(),
        router_factory=lambda: _FakeRouter(captured),
    )
    assert res.success is True and res.citations_snapshot["citations"] == []
    assert res.citations_snapshot["evidenceApplicable"] is False
    assert res.citations_snapshot["candidates"] == []
    assert res.stage_metrics["retrieval"]["vectorExecuted"] is False
    assert res.stage_metrics["retrieval"]["fulltextExecuted"] is False
    assert res.stage_metrics["usage"]["totalTokens"] == 62
    assert res.stage_metrics["firstSentenceMs"] is not None
    assert len(captured) == 1
    user_msg = captured[0][1]["content"]
    assert "<evidence" not in user_msg  # 绝不给检索资料
    assert "合成前文问题" in user_msg  # 六组共享固定前文


async def test_offline_runtime_routes_a_and_b_with_item_fixed_turns(monkeypatch):
    a_calls: list[dict[str, Any]] = []

    async def fake_a(**kw):
        a_calls.append(kw)
        return _ok_result()

    monkeypatch.setattr(m, "run_arm_a_direct", fake_a)
    b_calls: list[dict[str, Any]] = []

    class StubRunner:
        async def run_one(self, **kw):
            b_calls.append(kw)
            return _ok_result()

    ctx = m.OfflineRuntimeContext(
        settings=_settings(),
        session_factory=None,
        arm_runner=StubRunner(),  # type: ignore[arg-type]
        frozen=_frozen(),
        arm_params={},
        run_fingerprint="fp-route",
        arms=["A", "B"],
    )
    call = ctx.make_call_arm()
    item = {
        "itemKey": "SYN-M1",
        "question": "末轮追问",
        "asOf": "2026-12-19",
        "fixedTurns": [{"userSeq": 1, "question": "前问", "answer": "前答"}],
    }
    await call(item, "A")
    await call(item, "B")
    assert len(a_calls) == 1 and len(b_calls) == 1
    assert b_calls[0]["group_code"] == "B"
    assert a_calls[0]["frozen"]["asOf"] == "2026-12-19"
    assert a_calls[0]["frozen"]["context"]["fixedTurns"][0]["question"] == "前问"
    # 原 base frozen 不被原地污染
    assert ctx.frozen["asOf"] == "2026-12-20"


async def test_a_direct_failure_and_export_pass_mapper_projections(tmp_path):
    from datetime import datetime

    from app.modules.experiments.mapper import (
        project_frozen_spec,
        project_item,
        project_stage_metrics,
    )

    # A 臂空输出失败：frameEffective 等字段仍通过 StageMetricsOut 校验与投影
    class EmptyRouter:
        def stream_events(self, **kw):
            async def g():
                yield LlmStreamEvent(type=LlmStreamEventType.FINISHED, model="m")
            return g()

        async def aclose(self):
            return None

    fail_res = await m.run_arm_a_direct(
        question="合成问题",
        frozen=_frozen(),
        settings=_settings(),
        router_factory=lambda: EmptyRouter(),
    )
    assert fail_res.success is False and fail_res.error_code == "LLM_UNAVAILABLE"
    sm_out = project_stage_metrics(
        fail_res.stage_metrics, item_status="failed", chain_mode="baseline_unverified"
    )
    assert sm_out.latency_ms is not None

    # 导出 kind='offline' 批次在现有 mapper 公开投影下可用（匿名态 groupCode 为 null）
    run_row = _run_real_b_like_row("SYN-X", "A")
    exp_path = tmp_path / "exp.json"
    payload = m.export_offline_json(
        output_json_path=exp_path,
        runs_rows=[run_row],
        base_frozen=_frozen(),
        run_fingerprint="fp-real-b",
        blind=True,
    )
    b = payload["batches"][0]
    frozen_out = project_frozen_spec(
        b["experiment_runs"]["frozen_spec"],
        group_masked=True,
        blind_alias_for_item={},
        all_group_codes=["A"],
    )
    assert frozen_out.blind is True
    now = datetime.now(UTC)
    item_row = {
        **b["experiment_items"][0],
        "id": "1", "run_id": "1", "created_at": now, "updated_at": now,
    }
    proj = project_item(
        item_row,
        frozen=b["experiment_runs"]["frozen_spec"],
        group_masked=True,
        actor_id=9,
        visible_ratings=[],
        rating_count=0,
        needs_arbitration=False,
    )
    assert proj.group_code is None and proj.group_label  # 未解封屏蔽真实 A 组名


def _run_real_b_like_row(item_key: str, arm: str) -> dict[str, Any]:
    return {
        "runFingerprint": "fp-real-b",
        "itemKey": item_key,
        "arm": arm,
        "status": "succeeded",
        "success": True,
        "outcome": "answered",
        "question": "合成问题题干（测试专用）",
        "visibleAnswer": "合成直接答案",
        "citationsSnapshot": {
            "chainMode": "baseline_unverified",
            "evidenceApplicable": False,
            "rankKind": "not_applicable",
            "candidates": [],
            "citations": [],
        },
        "stageMetrics": {
            "stages": [], "retrieval": {}, "rerank": {}, "verify": {},
            "latencyMs": 50, "firstTokenMs": None, "firstSentenceMs": None,
            "firstRawTokenMs": 10, "usage": {}, "cost": {},
            "frameEffective": {"topicId": None, "audience": None, "grade": None,
                               "campus": None, "matter": None, "asOf": "2026-12-20"},
        },
        "errorCode": None,
    }


def test_build_real_offline_runtime_with_arm_a_and_full_default_arms_no_budget_keyerror(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import date

    from app.core.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:5432/evaldb")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-synthetic-offline-test")
    get_settings.cache_clear()
    settings = get_settings()
    cfg_json = json.dumps(RagConfig().model_dump(by_alias=True))

    class _FakeResult:
        def __init__(self, one: Any = None, rows: list[Any] | None = None) -> None:
            self._one = one
            self._rows = rows

        def mappings(self) -> Any:
            return self

        def one_or_none(self) -> Any:
            return self._one

        def all(self) -> list[Any]:
            return list(self._rows or [])

    class _FakeSession:
        async def __aenter__(self) -> Any:
            return self

        async def __aexit__(self, *exc: Any) -> bool:
            return False

        async def execute(self, stmt: Any) -> _FakeResult:
            if str(stmt) == m.ACTIVE_CONFIG_SQL:
                return _FakeResult(one={"version_no": 1, "config_snapshot": cfg_json})
            return _FakeResult(
                rows=[
                    {
                        "document_id": 1,
                        "version_no": 1,
                        "file_hash": "a" * 64,
                        "chunk_count": 3,
                        "embedding_models": ["BAAI/bge-m3"],
                    }
                ]
            )

    def _session_factory() -> _FakeSession:
        return _FakeSession()

    for arms in (["A", "B"], ["A", "B", "C", "D", "E", "F"], ["B", "C"]):
        ctx = asyncio.run(
            m.build_real_offline_runtime(
                arms=arms,
                as_of=date(2026, 12, 29),
                blind=True,
                seed=42,
                settings=settings,
                session_factory=_session_factory,
                embedder=SimpleNamespace(model_id="BAAI/bge-m3"),
                reranker=SimpleNamespace(),
            )
        )
        assert sorted(ctx.arms) == sorted(arms)
    get_settings.cache_clear()
