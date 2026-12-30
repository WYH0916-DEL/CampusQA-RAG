"""#202 自定义重排方案臂：契约、冻结预算、并发隔离与执行轨迹测试。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from campusqa_shared.llm.llm_types import LlmStreamEvent, LlmStreamEventType, LlmUsage
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate
from pydantic import SecretStr, ValidationError

from app.modules.experiments.constants import BEIJING
from app.modules.experiments.freeze import build_frozen_spec
from app.modules.experiments.mapper import (
    project_frozen_spec,
    project_item,
    project_summary,
)
from app.modules.experiments.runner import ArmSpec, ExperimentArmRunner, arm_spec_from_frozen
from app.modules.experiments.schemas import ExperimentCreateRequest

VALID_SNAP = "csnap_" + "a" * 64
TODAY = datetime.now(BEIJING).date().isoformat()


def _base(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "question": "奖学金申请条件是什么",
        "asOf": TODAY,
        "snapshotId": VALID_SNAP,
    }
    body.update(overrides)
    return body


def _arm(key: str, engine: str, *, alpha: float | None = None, top_k: int = 5) -> dict[str, Any]:
    scheme: dict[str, Any] = {"retrieval": "rrf", "rerankEngine": engine, "topK": top_k}
    if alpha is not None:
        scheme["bm25Alpha"] = alpha
    return {"armKey": key, "label": f"方案 {key}", "scheme": scheme}


def test_custom_arm_contract_mutual_exclusion_and_whitelist() -> None:
    legacy = ExperimentCreateRequest(**_base(groups=["D", "B"]))
    assert legacy.groups == ["B", "D"] and legacy.custom_arms is None
    assert legacy.mode == "legacy"

    customs = ExperimentCreateRequest(
        **_base(
            customArms=[
                _arm("z_arm", "bm25_rrf", alpha=0.3),
                _arm("a_off", "disabled"),
            ]
        )
    )
    assert customs.groups is None and customs.mode == "custom"
    assert [arm.arm_key for arm in customs.custom_arms or []] == ["a_off", "z_arm"]
    assert customs.normalized_custom_arms() == [
        {
            "armKey": "a_off",
            "label": "方案 a_off",
            "scheme": {"retrieval": "rrf", "rerankEngine": "disabled", "topK": 5},
        },
        {
            "armKey": "z_arm",
            "label": "方案 z_arm",
            "scheme": {
                "retrieval": "rrf",
                "rerankEngine": "bm25_rrf",
                "topK": 5,
                "bm25Alpha": 0.3,
            },
        },
    ]

    six = [_arm(f"arm{i}", "disabled") for i in range(6)]
    assert len(ExperimentCreateRequest(**_base(customArms=six)).custom_arms or []) == 6

    with pytest.raises(ValidationError):
        ExperimentCreateRequest(**_base(groups=["B", "C"], customArms=customs.custom_arms))
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(**_base())
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(**_base(customArms=[_arm("only", "disabled")]))
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            **_base(customArms=[_arm("dup", "disabled"), _arm("dup", "bm25_rrf")])
        )
    for bad_arm in (
        {"armKey": "Bad", "label": "x", "scheme": {"rerankEngine": "disabled"}},
        {"armKey": "okkey", "label": "x\n", "scheme": {"rerankEngine": "disabled"}},
        {"armKey": "okkey", "label": "x", "scheme": {"rerankEngine": "e4_colbert"}},
        {"armKey": "okkey", "label": "x", "scheme": {"rerankEngine": "disabled", "url": "http://x"}},
        {
            "armKey": "okkey",
            "label": "x",
            "scheme": {"rerankEngine": "disabled", "configSnapshot": {}},
        },
        {
            "armKey": "okkey",
            "label": "x",
            "scheme": {"rerankEngine": "disabled", "rerankThreshold": 0.1},
        },
        {"armKey": "okkey", "label": "x", "scheme": {"rerankEngine": "bm25_rrf", "bm25Alpha": 1.1}},
        {"armKey": "okkey", "label": "x", "scheme": {"rerankEngine": "disabled", "topK": 21}},
        {
            "armKey": "okkey",
            "label": "x",
            "scheme": {"rerankEngine": "disabled", "rerankThreshold": 0.2},
        },
    ):
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(
                **_base(customArms=[_arm("other", "disabled"), bad_arm])
            )

    # legacy rerunGroups 规则保持不变
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            **_base(
                groups=["B", "C"],
                parentRunId="1",
                rerunGroups=["X"],
            )
        )
    custom_rerun = ExperimentCreateRequest(
        **_base(
            customArms=[_arm("arm_b", "disabled"), _arm("arm_a", "bm25_rrf")],
            parentRunId="1",
            rerunGroups=["arm_b"],
        )
    )
    assert custom_rerun.rerun_groups == ["arm_b"]
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(
            **_base(
                customArms=[_arm("arm_b", "disabled"), _arm("arm_a", "bm25_rrf")],
                parentRunId="1",
                rerunGroups=["missing"],
            )
        )


def _settings() -> Any:
    return SimpleNamespace(
        deepseek_model="fake-model",
        deepseek_api_key=SecretStr("fake-key"),
        llm_max_tokens=2048,
        experiment_llm_input_price_per_million=2.0,
        experiment_llm_output_price_per_million=8.0,
        experiment_llm_price_date="2026-12-30",
        experiment_item_timeout_seconds=30,
        llm_connect_timeout_seconds=5.0,
        llm_read_timeout_seconds=10.0,
        llm_retry_backoff_seconds=0.1,
    )


def _frozen() -> dict[str, Any]:
    cfg = RagConfig(topK=5, similarityThreshold=0.45, rerankThreshold=0.35)
    arms = ExperimentCreateRequest(
        **_base(
            customArms=[
                _arm("bge_off", "disabled", top_k=2),
                _arm("bm25a03", "bm25_rrf", alpha=0.3, top_k=2),
            ]
        )
    ).normalized_custom_arms()
    return build_frozen_spec(
        groups=["bge_off", "bm25a03"],
        target_groups=["bge_off", "bm25a03"],
        custom_arms=arms,
        as_of=datetime.now(BEIJING).date(),
        question="奖学金申请条件是什么",
        topic_id=None,
        config=cfg,
        config_version_no=1,
        corpus_block={
            "snapshotId": VALID_SNAP,
            "indexVersion": "test",
            "embeddingModelId": "fake-embed",
            "embeddingDimension": 4,
            "embeddingModels": ["fake-embed"],
            "embeddingSpaceMatched": True,
            "documentCount": 1,
            "chunkCount": 3,
            "documents": [],
        },
        models_block={
            "provider": "deepseek",
            "modelId": "fake-model",
            "modelConfigured": True,
            "maxTokens": 2048,
            "allowFailover": False,
        },
        settings=_settings(),
    )


def test_custom_freeze_budget_slots_and_no_migration_metadata() -> None:
    frozen = _frozen()
    assert frozen["mode"] == "custom"
    assert frozen["customSchemaVersion"] == "custom-arm-v1"
    assert frozen["budget"]["estimatedCalls"] == 4
    assert frozen["budget"]["maxLlmCalls"] == 2
    assert set(frozen["arms"]) == {"bge_off", "bm25a03"}
    assert [a["armKey"] for a in frozen["customArms"]] == ["bge_off", "bm25a03"]
    assert all("slotCode" not in arm for arm in frozen["customArms"])
    assert frozen["arms"]["bm25a03"]["rerankExecuted"] is True
    assert frozen["arms"]["bm25a03"]["rerankThreshold"] is None
    assert frozen["configSnapshot"] == {
        "topK": 5,
        "similarityThreshold": 0.45,
        "rerankThreshold": 0.35,
        "rerankEnabled": True,
        "faqHitThreshold": 0.92,
        "contextTurns": 5,
        "temperature": 0.2,
    }
    spec = arm_spec_from_frozen(frozen, "bm25a03")
    assert spec is not None and spec.arm_key == "bm25a03"
    assert arm_spec_from_frozen(frozen, "other_arm") is None

    three = ExperimentCreateRequest(
        **_base(
            customArms=[
                _arm("bge", "bge_reranker_v2_m3"),
                _arm("bm", "bm25_rrf"),
                _arm("off", "disabled"),
            ]
        )
    ).normalized_custom_arms()
    frozen3 = build_frozen_spec(
        groups=["bge", "bm", "off"],
        target_groups=["bge", "bm", "off"],
        custom_arms=three,
        as_of=datetime.now(BEIJING).date(),
        question="奖学金申请条件是什么",
        topic_id=None,
        config=RagConfig(),
        config_version_no=1,
        corpus_block={
            "snapshotId": VALID_SNAP,
            "indexVersion": "test",
            "embeddingModelId": "fake-embed",
            "embeddingDimension": 4,
            "embeddingModels": ["fake-embed"],
            "embeddingSpaceMatched": True,
            "documentCount": 1,
            "chunkCount": 3,
            "documents": [],
        },
        models_block={
            "provider": "deepseek",
            "modelId": "fake-model",
            "modelConfigured": True,
            "maxTokens": 2048,
            "allowFailover": False,
        },
        settings=_settings(),
    )
    assert frozen3["budget"]["estimatedCalls"] == 7
    assert frozen3["budget"]["maxLlmCalls"] == 3


def test_custom_mapper_projects_real_arm_keys_and_offline_references() -> None:
    frozen = _frozen()
    now = datetime.now(UTC)
    run_row = {
        "id": 1,
        "question": "奖学金申请条件是什么",
        "kind": "sandbox",
        "status": "succeeded",
        "groups": ["bge_off", "bm25a03"],
        "unlocked_at": None,
        "parent_run_id": None,
        "estimated_calls": 4,
        "revision": 1,
        "item_count": 2,
        "succeeded_count": 2,
        "failed_count": 0,
        "cancelled_count": 0,
        "created_by": 1,
        "created_at": now,
        "started_at": now,
        "finished_at": now,
        "updated_at": now,
    }
    summary = project_summary(run_row, frozen=frozen)
    assert summary.mode == "custom" and summary.groups == []
    assert summary.group_count == 2
    assert [arm.arm_key for arm in summary.custom_arms or []] == ["bge_off", "bm25a03"]
    assert any(
        ref.arm_key == "E4" and ref.online is False
        for ref in summary.offline_references or []
    )

    fs = project_frozen_spec(
        frozen,
        group_masked=False,
        blind_alias_for_item={},
        all_group_codes=[],
    )
    assert fs.mode == "custom" and fs.custom_schema_version == "custom-arm-v1"
    assert [arm.arm_key for arm in fs.custom_arms] == ["bge_off", "bm25a03"]
    assert [arm.group_code for arm in fs.arms] == ["bge_off", "bm25a03"]
    assert fs.arms[1].params.rerank_executed is True
    assert fs.arms[1].params.rerank_threshold is None

    item = project_item(
        {
            "id": 11,
            "run_id": 1,
            "group_code": "bm25a03",
            "status": "succeeded",
            "outcome": "answered",
            "visible_answer": "奖学金申请条件[1]",
            "citations_snapshot": "{}",
            "stage_metrics": "{}",
            "error_code": None,
            "revision": 1,
            "created_at": now,
            "updated_at": now,
        },
        frozen=frozen,
        group_masked=False,
        actor_id=1,
        visible_ratings=[],
        rating_count=0,
        needs_arbitration=False,
    )
    assert item.group_code == "bm25a03"
    assert item.group_label == "方案 bm25a03"


class _FakeRouter:
    def __init__(self, answer: str = "根据奖学金管理办法，符合条件可以申请[1]。") -> None:
        self.answer = answer

    async def stream_events(self, **kwargs: Any) -> AsyncIterator[LlmStreamEvent]:
        yield LlmStreamEvent(
            type=LlmStreamEventType.DELTA, delta=self.answer, model="fake-llm"
        )
        yield LlmStreamEvent(
            type=LlmStreamEventType.FINISHED,
            delta="",
            model="fake-llm",
            usage=LlmUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        )

    async def aclose(self) -> None:
        return None


class _FakeEmbedder:
    model_id = "fake-embed"

    async def embed_query(self, text: str) -> list[float]:
        return [0.1, 0.2, 0.3, 0.4]


class _FakeSearcher:
    def _fresh(self) -> list[EvidenceCandidate]:
        return [
            EvidenceCandidate(
                chunk_id=101,
                document_id=1,
                version_no=1,
                doc_title="奖学金办法",
                section_title="申请条件",
                page_no=1,
                page_end=1,
                content="奖学金申请条件包括综合测评和学业成绩要求。",
                vector_rank=1,
                vector_score=0.91,
                fulltext_rank=1,
                fulltext_score=1.2,
            ),
            EvidenceCandidate(
                chunk_id=102,
                document_id=1,
                version_no=1,
                doc_title="奖学金办法",
                section_title="评审流程",
                page_no=2,
                page_end=2,
                content="奖学金评审流程由学院初审和学校复审组成。",
                vector_rank=2,
                vector_score=0.72,
                fulltext_rank=2,
                fulltext_score=0.8,
            ),
            EvidenceCandidate(
                chunk_id=103,
                document_id=1,
                version_no=1,
                doc_title="奖学金办法",
                section_title="附则",
                page_no=3,
                page_end=3,
                content="本条款仅说明材料归档。",
                vector_rank=3,
                vector_score=0.51,
                fulltext_rank=3,
                fulltext_score=0.2,
            ),
        ]

    async def vector_query(self, **kwargs: Any) -> tuple[list[EvidenceCandidate], str]:
        return self._fresh(), VALID_SNAP

    async def fulltext_query(self, **kwargs: Any) -> tuple[list[EvidenceCandidate], str]:
        return self._fresh(), VALID_SNAP


class _ScoringReranker:
    async def score_pairs(self, query: str, passages: list[str]) -> list[float]:
        return [3.0 for _ in passages]


@pytest.mark.anyio
async def test_custom_arms_concurrent_do_not_cross_trace_or_results() -> None:
    frozen = _frozen()
    specs = [arm_spec_from_frozen(frozen, key) for key in ("bge_off", "bm25a03")]
    assert all(spec is not None for spec in specs)
    alpha_spec = next(s for s in specs if s and s.arm_key == "bm25a03")
    off_spec = next(s for s in specs if s and s.arm_key == "bge_off")
    runner = ExperimentArmRunner(
        _FakeSearcher(),  # type: ignore[arg-type]
        _settings(),
        embedder=_FakeEmbedder(),
        reranker=_ScoringReranker(),
        router_factory=_FakeRouter,
    )
    results = await asyncio.gather(
        runner.run_one(
            question="奖学金申请条件是什么",
            arm_spec=alpha_spec,
            frozen=frozen,
            cancel_event=asyncio.Event(),
            request_id="req-alpha",
        ),
        runner.run_one(
            question="奖学金申请条件是什么",
            arm_spec=off_spec,
            frozen=frozen,
            cancel_event=asyncio.Event(),
            request_id="req-off",
        ),
    )
    alpha_res, off_res = results
    assert alpha_res.success is True and off_res.success is True
    assert alpha_res.stage_metrics["rerank"]["executed"] is True
    assert alpha_res.stage_metrics["rerank"]["engine"] == "bm25_rrf"
    assert alpha_res.stage_metrics["rerank"]["schemeVersion"] == "custom-arm-v1"
    assert alpha_res.stage_metrics["rerank"]["bm25Alpha"] == 0.3
    assert alpha_res.stage_metrics["rerank"]["threshold"] is None
    assert alpha_res.stage_metrics["rerank"]["modelId"] == "bm25_rrf"
    assert off_res.stage_metrics["rerank"]["executed"] is False
    assert off_res.stage_metrics["rerank"]["engine"] == "disabled"
    assert off_res.stage_metrics["rerank"]["bm25Alpha"] is None
    alpha_candidates = alpha_res.citations_snapshot["candidates"]
    off_candidates = off_res.citations_snapshot["candidates"]
    assert alpha_candidates and off_candidates
    assert all(c["rerankEngine"] == "bm25_rrf" for c in alpha_candidates)
    assert all(c["bm25Alpha"] == 0.3 for c in alpha_candidates)
    assert all(c["rerankEngine"] == "disabled" for c in off_candidates)
    assert all(c["rerankScore"] is None for c in off_candidates)
    assert all(c["rankKind"] == "fusion_rrf" for c in alpha_candidates + off_candidates)
    assert len([c for c in alpha_candidates if c["kept"]]) == 2
    assert len([c for c in off_candidates if c["kept"]]) == 2


@pytest.mark.anyio
async def test_run_one_signature_legacy_and_custom_validation() -> None:
    frozen = _frozen()
    runner = ExperimentArmRunner(
        _FakeSearcher(),  # type: ignore[arg-type]
        _settings(),
        embedder=_FakeEmbedder(),
        router_factory=_FakeRouter,
    )
    legacy_frozen = dict(frozen)
    legacy_frozen.pop("mode", None)
    legacy_frozen.pop("customSchemaVersion", None)
    legacy_frozen.pop("customArms", None)
    legacy_res = await runner.run_one(
        question="奖学金申请条件是什么",
        group_code="B",
        frozen=legacy_frozen,
        cancel_event=asyncio.Event(),
        request_id="req-legacy",
    )
    assert legacy_res.success is True
    assert legacy_res.citations_snapshot["rankKind"] == "single_fulltext"

    with pytest.raises(ValueError):
        await runner.run_one(
            question="q",
            frozen=frozen,
            cancel_event=asyncio.Event(),
            request_id="none",
        )
    with pytest.raises(ValueError):
        await runner.run_one(
            question="q",
            group_code="B",
            arm_spec=ArmSpec(arm_key="x", label="x"),
            frozen=frozen,
            cancel_event=asyncio.Event(),
            request_id="both",
        )
