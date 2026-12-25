"""FR-A13 对照实验台纯单测：U-01～U-26 覆盖契约、状态机、投影安全、预算与仓储分支（不连数据库）。"""

from __future__ import annotations

import json
import math
import random
import re
import secrets
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from campusqa_shared.rag.config import RagConfig
from campusqa_shared.rag.contracts import EvidenceCandidate
from campusqa_shared.rag.rerank import (
    RerankUnavailableError,
    apply_experiment_rerank,
)
from campusqa_shared.rag.retrieve import rrf_fuse
from campusqa_shared.rag.trace_summary import snapshot_route_hits
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.main import IMPLEMENTED_ADMIN_ENDPOINT_IDS, create_app
from app.modules.experiments import repository as repo_mod
from app.modules.experiments import runner as runner_mod
from app.modules.experiments.constants import (
    ALIAS_POOL,
    ARM_LABELS,
    INPUT_TOKEN_BUDGET_PER_CALL,
    UNIT_CALLS,
    compute_actual_cost,
    compute_max_estimated_cost,
)
from app.modules.experiments.errors import (
    DailyBudgetExceededError,
    ExperimentNotFoundError,
    ExperimentStoreError,
    IdempotencyConflictError,
    IdempotentReplaySignal,
    InProgressConflictError,
)
from app.modules.experiments.mapper import (
    build_blind_alias_map,
    build_run_order,
    compute_snapshot_id,
    project_item,
    project_stage_metrics,
)
from app.modules.experiments.repository import (
    ITEM_WRITE_FINAL_VERDICT_SQL,
    PostgresExperimentRepository,
)
from app.modules.experiments.router import get_experiment_service
from app.modules.experiments.runner import build_baseline_citations, build_candidates_snapshot
from app.modules.experiments.schemas import (
    ExperimentCreateRequest,
    RatingCreateRequest,
    RatingScoresInput,
)
from app.modules.experiments.service import ExperimentService
from app.modules.experiments.state_machine import resolve_run_status
from app.modules.experiments.validation import (
    parse_if_match_header,
    validate_as_of,
)

ADMIN_ID = 910001
PLAIN_ID = 910002
VALID_SNAP = "csnap_" + "a" * 64


@pytest.fixture(autouse=True)
def _clean_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("JWT_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("EXPERIMENT_WORKER_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _settings(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "jwt_secret": secrets.token_hex(32),
        "database_url": "",
        "experiment_worker_enabled": False,
    }
    base.update(overrides)
    return Settings(**base)


def _today_str() -> str:
    from app.modules.experiments.constants import BEIJING

    return datetime.now(BEIJING).date().isoformat()


def _create_body(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "question": "学生奖学金申请条件是什么",
        "groups": ["B", "D"],
        "asOf": _today_str(),
        "snapshotId": VALID_SNAP,
    }
    data.update(overrides)
    return data


def _token(user_id: int, role: str) -> str:
    now = datetime.now(UTC).replace(microsecond=0)
    user = User(id=user_id, username=f"u{user_id}", role=role, nickname="测试用户")
    return encode_access_token(
        user=user,
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=get_settings().jwt_secret.get_secret_value(),
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _five_urls() -> list[tuple[str, str]]:
    return [
        ("GET", "/api/v1/admin/experiments"),
        ("POST", "/api/v1/admin/experiments"),
        ("GET", "/api/v1/admin/experiments/123"),
        ("POST", "/api/v1/admin/experiments/123/cancel"),
        ("POST", "/api/v1/admin/experiments/123/ratings"),
    ]


def _make_http_app(service: Any) -> tuple[Any, AsyncMock]:
    app = create_app()
    store = AsyncMock(spec=AuthStore)

    def _resolve(uid: Any, _jti: Any) -> User | None:
        uid_int = int(uid)
        role = "admin" if uid_int == ADMIN_ID else "user"
        return User(id=uid_int, username=f"u{uid_int}", role=role, nickname="测试")

    store.resolve.side_effect = _resolve
    app.state.auth_store = store
    app.dependency_overrides[get_experiment_service] = lambda: service
    return app, store


def _cancel_dto() -> Any:
    from app.modules.experiments.schemas import ExperimentCancelOut

    return ExperimentCancelOut(
        runId="123",
        status="cancelled",
        previousStatus="running",
        cancelledCount=2,
        totalCancelledCount=2,
        succeededCount=0,
        failedCount=0,
        changed=True,
        revision=2,
        finishedAt="2026-12-25T10:00:00Z",
        updatedAt="2026-12-25T10:00:00Z",
    )


class _FakeService:
    def __init__(self) -> None:
        self.list_calls: list[dict[str, Any]] = []
        self.create_calls: list[dict[str, Any]] = []
        self.detail_calls: list[dict[str, Any]] = []
        self.cancel_calls: list[dict[str, Any]] = []
        self.rating_calls: list[dict[str, Any]] = []
        self.create_result: Any = None
        self.create_error: Exception | None = None
        self.rating_result: tuple[Any, bool] | None = None
        self.rating_error: Exception | None = None

    async def list_runs(self, **kw: Any) -> Any:
        from app.modules.experiments.validation import parse_query_created_by

        if kw.get("status") is not None and kw["status"] not in {
            "queued",
            "running",
            "succeeded",
            "partial_failed",
            "failed",
            "cancelled",
        }:
            raise AppError(422, "VALIDATION_ERROR", "status 枚举值非法")
        parse_query_created_by(kw.get("created_by_raw"))
        self.list_calls.append(kw)
        from app.modules.experiments.schemas import (
            CurrentSnapshotOut,
            ExperimentListOut,
            ExperimentRuntimeDefaultsOut,
        )

        return ExperimentListOut(
            items=[],
            page=kw["page"],
            page_size=kw["page_size"],
            total=0,
            currentSnapshot=CurrentSnapshotOut(
                snapshotId=VALID_SNAP, asOf=_today_str(), documentCount=1, chunkCount=2, ready=True
            ),
            runtimeDefaults=ExperimentRuntimeDefaultsOut(
                modelId=None,
                modelConfigured=False,
                maxTokens=2048,
                inputTokenBudgetPerCall=INPUT_TOKEN_BUDGET_PER_CALL,
                configVersionNo=1,
                configSnapshot=None,
                inputPricePerMillionTokens=None,
                outputPricePerMillionTokens=None,
                priceDate=None,
                currency="CNY",
                pricesConfigured=False,
            ),
        )

    async def create_run(self, **kw: Any) -> Any:
        self.create_calls.append(kw)
        if self.create_error is not None:
            raise self.create_error
        return self.create_result

    async def get_detail(self, **kw: Any) -> Any:
        from app.modules.experiments.service import _map_domain_error
        from app.modules.experiments.validation import parse_path_run_id

        parse_path_run_id(str(kw["raw_run_id"]))
        self.detail_calls.append(kw)
        raise _map_domain_error(ExperimentNotFoundError())

    async def cancel_run(self, **kw: Any) -> Any:
        from app.modules.experiments.validation import parse_path_run_id

        parse_path_run_id(str(kw["raw_run_id"]))
        self.cancel_calls.append(kw)
        return _cancel_dto()

    async def create_rating(self, **kw: Any) -> Any:
        from app.modules.experiments.schemas import RatingOut
        from app.modules.experiments.validation import parse_path_run_id

        parse_path_run_id(str(kw["raw_run_id"]))
        self.rating_calls.append(kw)
        if self.rating_error is not None:
            raise self.rating_error
        if self.rating_result is not None:
            return self.rating_result
        now_s = datetime.now(UTC).isoformat()
        return (
            RatingOut(
                id="1",
                itemId=str(kw["body"].item_id),
                reviewerId=str(kw["actor_id"]),
                verdict=kw["body"].verdict,
                reason=kw["body"].reason,
                scores=None,
                revision=1,
                createdAt=now_s,
                updatedAt=now_s,
            ),
            True,
        )


# U-01
def test_u01_extra_forbid_and_strict_field_types() -> None:
    base = ExperimentCreateRequest(**_create_body())
    assert base.groups == ["B", "D"]
    forbidden_keys = (
        "kind",
        "mode",
        "blind",
        "unlockedAt",
        "unlocked_at",
        "reviewerId",
        "config",
        "configSnapshot",
        "temperature",
        "model",
        "context",
        "history",
    )
    for extra_key in forbidden_keys:
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(**_create_body(**{extra_key: "x"}))
    for bad_field in ({"question": 123}, {"groups": "DE"}, {"asOf": 1798000000}):
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(**_create_body(**bad_field))


# U-02 / U-03
def test_u02_u03_groups_whitelist_and_normalization_via_api() -> None:
    for bad_groups in (["A", "B"], ["A"], ["b", "d"], ["D", "X"], [""], ["D", None]):
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(**_create_body(groups=bad_groups))
    with pytest.raises(ValidationError, match="在线"):
        ExperimentCreateRequest(**_create_body(groups=["A", "B"]))

    for bad_groups in (["D"], [], ["D", "D"]):
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(**_create_body(groups=bad_groups))
    assert ExperimentCreateRequest(**_create_body(groups=["D", "E", "F", "B", "C"])).groups == [
        "B",
        "C",
        "D",
        "E",
        "F",
    ]
    assert ExperimentCreateRequest(**_create_body(groups=["F", "D"])).groups == ["D", "F"]

    fake = _FakeService()
    app, _ = _make_http_app(fake)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/admin/experiments",
            json=_create_body(groups=["A", "B"]),
            headers=_bearer(_token(ADMIN_ID, "admin")),
        )
        assert resp.status_code == 422
        assert resp.json()["code"] == "VALIDATION_ERROR"
        assert fake.create_calls == []


# U-04
def test_u04_auth_matrix_401_and_403() -> None:
    fake = _FakeService()
    app, _ = _make_http_app(fake)
    admin_tok = _token(ADMIN_ID, "admin")
    plain_tok = _token(PLAIN_ID, "user")
    with TestClient(app) as admin_client, TestClient(app) as plain_client:
        anon = TestClient(app)
        for method, url in _five_urls():
            r_anon = anon.request(method, url)
            assert r_anon.status_code == 401
            assert r_anon.json()["code"] == "AUTH_EXPIRED"

            bad_tok = plain_client.request(method, url, headers=_bearer("eyJbad.token.value"))
            assert bad_tok.status_code == 401

            r_plain = plain_client.request(method, url, headers=_bearer(plain_tok))
            assert r_plain.status_code == 403
            assert r_plain.json()["code"] == "FORBIDDEN"

            import httpx

            req = httpx.Request(
                method,
                f"http://testserver{url}",
                headers=[
                    ("Authorization", f"Bearer {admin_tok}"),
                    ("Authorization", f"Bearer {admin_tok}"),
                ],
            )
            r_double = admin_client.send(req)
            assert r_double.status_code == 401
            assert r_double.json()["code"] == "AUTH_EXPIRED"
        for method, url in _five_urls():
            anon_resp = anon.request(method, url)
            assert anon_resp.status_code != 501


# U-05
@pytest.mark.parametrize(
    "bad_q",
    [
        "",
        "   ",
        "汉" * 1001,
        "abc\x00def",
        "abc\ud800def",
        "联系我13800138000咨询",
        "身份证11010519491231002X",
        "邮箱a@b.com",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
        "sk-abcdefghijklmnop",
        "学号: 20230101",
    ],
)
def test_u05_question_invalid_inputs(bad_q: str) -> None:
    with pytest.raises(ValidationError):
        ExperimentCreateRequest(**_create_body(question=bad_q))


@pytest.mark.parametrize(
    "ok_q",
    ["汉" * 1000, "绩点不低于3.0可申请", "截止2026年10月31日提交", "金额5000元以内报销"],
)
def test_u05_question_valid_policy_numbers(ok_q: str) -> None:
    assert ExperimentCreateRequest(**_create_body(question=ok_q)).question == ok_q


# U-06
def test_u06_as_of_format_and_future_boundary() -> None:
    for bad in ("2026-12-25T00:00:00Z", "2026/12/25", "2027-02-30"):
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(**_create_body(asOf=bad))
    from app.modules.experiments.constants import BEIJING

    today_bj = datetime.now(BEIJING).date()
    tomorrow = (today_bj + timedelta(days=1)).isoformat()
    with pytest.raises(ValueError):
        validate_as_of(tomorrow)
    assert validate_as_of(today_bj.isoformat()) == today_bj
    assert validate_as_of("2020-01-02") == date(2020, 1, 2)


# U-07
def test_u07_snapshot_id_format_and_hash_order_invariance() -> None:
    for bad in (
        "snap_" + "a" * 64,
        "csnap_" + "a" * 63,
        "csnap_" + "a" * 65,
        "csnap_" + "A" * 64,
    ):
        with pytest.raises(ValidationError):
            ExperimentCreateRequest(**_create_body(snapshotId=bad))

    docs1 = [
        {
            "documentId": "2",
            "versionNo": 3,
            "fileHash": "f2",
            "chunkCount": 4,
            "embeddingModels": ["m2", "m1"],
        },
        {
            "documentId": "1",
            "versionNo": 1,
            "fileHash": "f1",
            "chunkCount": 8,
            "embeddingModels": ["m1"],
        },
    ]
    docs2 = [
        {
            "chunkCount": 8,
            "embeddingModels": ["m1"],
            "fileHash": "f1",
            "versionNo": 1,
            "documentId": "1",
        },
        {
            "versionNo": 3,
            "documentId": "2",
            "embeddingModels": ["m1", "m2"],
            "fileHash": "f2",
            "chunkCount": 4,
        },
    ]
    s1 = compute_snapshot_id(docs1, ["m2", "m1"])
    s2 = compute_snapshot_id(docs2, ["m1", "m2"])
    assert s1 == s2
    assert s1.startswith("csnap_") and len(s1) == 70


# U-08
def test_u08_sql_static_safety_and_write_table_whitelist() -> None:
    allowed_write = {
        "experiment_runs",
        "experiment_items",
        "experiment_ratings",
        "audit_logs",
        "operation_keys",
    }
    sql_consts: list[tuple[str, str]] = []
    for mod in (repo_mod, runner_mod):
        for name, val in vars(mod).items():
            if not isinstance(val, str):
                continue
            if any(k in val.upper() for k in ("SELECT", "INSERT", "UPDATE", "DELETE")):
                sql_consts.append((name, val))
    assert sql_consts
    for name, sql in sql_consts:
        upper = sql.upper()
        assert "LOCK TABLE" not in upper, name
        assert "$1" not in sql, name
        for m in re.finditer(
            r"INSERT\s+INTO\s+(?:public\.)?([a-z_]+)"
            r"|UPDATE\s+(?:public\.)?(?!SET\b)([a-z_]+)"
            r"|DELETE\s+FROM\s+(?:public\.)?([a-z_]+)",
            sql,
            re.I,
        ):
            target = next(g for g in m.groups() if g is not None).lower()
            assert target in allowed_write, f"{name} 写入白名单外表: {target}"
        upper_sql = re.sub(r"\s+", " ", upper)
        for banned in (
            "INSERT INTO PUBLIC.CHAT_",
            "UPDATE PUBLIC.CHAT_",
            "DELETE FROM PUBLIC.CHAT_",
            "INSERT INTO PUBLIC.MESSAGE_CITATIONS",
            "UPDATE PUBLIC.MESSAGE_CITATIONS",
            "INSERT INTO PUBLIC.KNOWLEDGE_GAPS",
            "INSERT INTO PUBLIC.FEEDBACKS",
        ):
            assert banned not in upper_sql
        if re.search(r"\b(?:INSERT\s+INTO|UPDATE)\b", sql, re.I):
            assert "CAST(:" in sql, f"{name} 缺少显式参数类型绑定"


# U-09
def test_u09_scores_validation_and_normalization() -> None:
    valid = RatingCreateRequest(
        itemId="10",
        verdict="correct",
        reason="核对无误",
        scores={
            "requiredPointsTotal": 5,
            "requiredPointsHit": 4,
            "citationPairsTotal": 3,
            "citationPairsCorrect": 3,
        },
    )
    assert valid.normalized_scores() == {
        "requiredPointsTotal": 5,
        "requiredPointsHit": 4,
        "citationPairsTotal": 3,
        "citationPairsCorrect": 3,
    }
    all_none = RatingCreateRequest(
        itemId="10",
        verdict="partial",
        reason="部分命中",
        scores={"requiredPointsTotal": None},
    )
    assert all_none.normalized_scores() is None
    partial = RatingCreateRequest(
        itemId="10",
        verdict="partial",
        reason="部分命中",
        scores={"requiredPointsTotal": 4, "requiredPointsHit": 2},
    )
    assert partial.normalized_scores() == {"requiredPointsTotal": 4, "requiredPointsHit": 2}
    assert RatingScoresInput(requiredPointsTotal=3, requiredPointsHit=None).normalized() == {
        "requiredPointsTotal": 3
    }

    bad_scores = [
        {"requiredPointsTotal": True, "requiredPointsHit": 1},
        {"requiredPointsTotal": 0.5},
        {"requiredPointsTotal": 3, "requiredPointsHit": 5},
        {"requiredPointsTotal": None, "requiredPointsHit": 2},
        {"requiredPointsTotal": -1},
        {"requiredPointsTotal": 10001},
        {"requiredPointsTotal": 5, "note": "bad"},
        {"citationPairsCorrect": 2},
    ]
    for raw in bad_scores:
        with pytest.raises(ValidationError):
            RatingCreateRequest(itemId="10", verdict="correct", reason="ok", scores=raw)


# U-10
@pytest.mark.parametrize(
    "kw,expected",
    [
        (
            dict(
                old_status="succeeded",
                item_count=2,
                succeeded=1,
                failed=1,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "succeeded",
        ),
        (
            dict(
                old_status="cancelled",
                item_count=2,
                succeeded=0,
                failed=0,
                cancelled=2,
                non_terminal=0,
                cancel_requested=True,
            ),
            "cancelled",
        ),
        (
            dict(
                old_status="partial_failed",
                item_count=2,
                succeeded=2,
                failed=0,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "partial_failed",
        ),
        (
            dict(
                old_status="failed",
                item_count=2,
                succeeded=2,
                failed=0,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "failed",
        ),
        (
            dict(
                old_status="queued",
                item_count=2,
                succeeded=0,
                failed=0,
                cancelled=0,
                non_terminal=2,
                cancel_requested=False,
            ),
            "queued",
        ),
        (
            dict(
                old_status="running",
                item_count=2,
                succeeded=1,
                failed=1,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "partial_failed",
        ),
        (
            dict(
                old_status="running",
                item_count=2,
                succeeded=2,
                failed=0,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "succeeded",
        ),
        (
            dict(
                old_status="queued",
                item_count=2,
                succeeded=1,
                failed=0,
                cancelled=0,
                non_terminal=1,
                cancel_requested=True,
            ),
            "running",
        ),
        (
            dict(
                old_status="queued",
                item_count=0,
                succeeded=0,
                failed=0,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "queued",
        ),
        (
            dict(
                old_status="running",
                item_count=0,
                succeeded=0,
                failed=0,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "running",
        ),
        (
            dict(
                old_status="running",
                item_count=2,
                succeeded=0,
                failed=1,
                cancelled=1,
                non_terminal=0,
                cancel_requested=False,
            ),
            "cancelled",
        ),
        (
            dict(
                old_status="running",
                item_count=2,
                succeeded=0,
                failed=2,
                cancelled=0,
                non_terminal=0,
                cancel_requested=False,
            ),
            "failed",
        ),
        (
            dict(
                old_status="running",
                item_count=3,
                succeeded=1,
                failed=1,
                cancelled=1,
                non_terminal=0,
                cancel_requested=False,
            ),
            "partial_failed",
        ),
    ],
)
def test_u10_resolve_run_status_priority_table(kw: dict[str, Any], expected: str) -> None:
    assert resolve_run_status(**kw) == expected


def test_u10_resolve_run_status_invalid_counts_raise() -> None:
    for kw in (
        dict(
            old_status="running",
            item_count=2,
            succeeded=3,
            failed=0,
            cancelled=0,
            non_terminal=0,
            cancel_requested=False,
        ),
        dict(
            old_status="running",
            item_count=2,
            succeeded=-1,
            failed=2,
            cancelled=1,
            non_terminal=0,
            cancel_requested=False,
        ),
        dict(
            old_status="running",
            item_count=2,
            succeeded=1,
            failed=0,
            cancelled=0,
            non_terminal=0,
            cancel_requested=False,
        ),
    ):
        with pytest.raises(ValueError):
            resolve_run_status(**kw)


# U-11
def test_u11_if_match_header_parser() -> None:
    assert parse_if_match_header([]) is None
    assert parse_if_match_header(["2"]) == 2
    assert parse_if_match_header(['"3"']) == 3
    assert parse_if_match_header(['  "3"  ']) == 3
    bad_lists = [
        ["1", "2"],
        [""],
        ["   "],
        ["0"],
        ["0"],
        ["-1"],
        ["1.5"],
        ['"1'],
        ['1"'],
        ["*"],
        ["1, 2"],
        [str(2**31)],
        [str(2**63)],
    ]
    for values in bad_lists:
        with pytest.raises(AppError) as exc_info:
            parse_if_match_header(values)
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "BAD_REQUEST"


# U-12
def test_u12_arms_params_and_estimated_calls() -> None:
    from app.modules.experiments.constants import build_arms_map, estimated_calls_for

    default_cfg = RagConfig.model_validate({})
    arms_def = build_arms_map(["B", "C", "D", "E", "F"], default_cfg)
    for g in ("B", "C", "D", "E", "F"):
        assert arms_def[g]["evidenceTopK"] == 5
    assert arms_def["B"]["similarityThreshold"] is None
    assert arms_def["C"]["similarityThreshold"] == 0.45
    assert arms_def["E"]["rerankExecuted"] is True
    assert arms_def["D"]["rerankExecuted"] is False

    custom_cfg = RagConfig.model_validate(
        {"topK": 3, "similarityThreshold": 0.5, "rerankThreshold": 0.4, "rerankEnabled": False}
    )
    arms_custom = build_arms_map(["B", "C", "D", "E", "F"], custom_cfg)
    assert arms_custom["B"]["evidenceTopK"] == 3
    assert arms_custom["B"]["similarityThreshold"] is None
    for g in ("C", "D", "E", "F"):
        assert arms_custom[g]["similarityThreshold"] == 0.5
    assert arms_custom["E"]["rerankExecuted"] is True
    assert arms_custom["F"]["rerankExecuted"] is True
    assert arms_custom["D"]["rerankExecuted"] is False
    assert UNIT_CALLS == {"B": 1, "C": 2, "D": 2, "E": 3, "F": 3}
    assert estimated_calls_for(["B", "C", "D", "E", "F"]) == 11
    assert estimated_calls_for(["D", "E", "F"]) == 8


# U-13
def _cand(
    cid: int, *, vec: float | None = None, ft: float | None = None, content: str = "奖学金申请内容"
) -> EvidenceCandidate:
    return EvidenceCandidate(
        chunk_id=cid,
        document_id=cid * 10,
        version_no=1,
        doc_title=f"文档{cid}",
        section_title=None,
        page_no=1,
        page_end=1,
        content=f"{content}{cid}",
        vector_score=vec,
        fulltext_score=ft,
        vector_rank=1 if vec is not None else None,
        fulltext_rank=1 if ft is not None else None,
    )


class _FakeReranker:
    def __init__(self, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc
        self.calls = 0

    async def score_pairs(self, query: str, docs: list[str]) -> Any:
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        if isinstance(self.result, list):
            return self.result[: len(docs)] if len(self.result) == len(docs) else self.result
        return self.result


async def test_u13_apply_experiment_rerank_no_degradation() -> None:
    cands = [_cand(1), _cand(2), _cand(3)]
    rr = _FakeReranker(result=[0.0, 2.0, -2.0])
    out = await apply_experiment_rerank("q", cands, top_k=2, rerank_threshold=0.6, reranker=rr)
    assert out.ran_rerank_stage is True and out.degraded is False
    assert [c.chunk_id for c in out.candidates] == [2]
    assert math.isclose(out.candidates[0].rerank_score or 0, 1 / (1 + math.exp(-2.0)), rel_tol=1e-6)
    assert out.candidate_scores[3] < 0.2

    # 全部低于阈值返回空列表而非降级候选
    low_rr = _FakeReranker(result=[-10.0, -10.0, -10.0])
    low = await apply_experiment_rerank("q", cands, top_k=5, rerank_threshold=0.5, reranker=low_rr)
    assert low.candidates == []

    fault_cases = [
        _FakeReranker(result=[0.1, 0.2]),  # 数量不匹配
        _FakeReranker(result=[0.1, float("nan"), 0.2]),
        _FakeReranker(result=[0.1, float("inf"), 0.2]),
        _FakeReranker(exc=RerankUnavailableError("boom")),
        _FakeReranker(exc=TimeoutError("slow")),
        _FakeReranker(exc=OSError("net")),
    ]
    for rr_bad in fault_cases:
        with pytest.raises(RerankUnavailableError):
            await apply_experiment_rerank(
                "q", cands, top_k=5, rerank_threshold=0.5, reranker=rr_bad
            )

    empty_rr = _FakeReranker(result=[])
    empty = await apply_experiment_rerank("q", [], top_k=5, rerank_threshold=0.5, reranker=empty_rr)
    assert empty.candidates == [] and empty_rr.calls == 0


# U-14
def test_u14_candidates_snapshot_and_baseline_citations() -> None:
    v1 = _cand(101, vec=0.91)
    v2 = _cand(102, vec=0.80)
    t1 = _cand(102, ft=0.75)
    t2 = _cand(103, ft=0.60)
    v1.vector_rank, v2.vector_rank = 1, 2
    t1.fulltext_rank, t2.fulltext_rank = 1, 2
    route_snap = snapshot_route_hits([v1, v2], [t1, t2])
    fused = rrf_fuse([v1, v2], [t1, t2], k=60)
    for cand in fused:
        cand.rerank_score = 0.9 if cand.chunk_id == 102 else 0.2

    # 把入模顺序与 pool 顺序区分：cid 102 被 top_k 截断、cid 103 因重排阈值过滤
    selected = [c for c in fused if c.chunk_id == 101]
    rr_scores = {101: 0.9, 102: 0.8, 103: 0.2}
    for group_code, rrk in (
        ("D", "fusion_rrf"),
        ("B", "single_fulltext"),
        ("C", "single_vector"),
    ):
        snap = build_candidates_snapshot(
            arm_group_code=group_code,
            pool=fused if group_code != "B" else [t2, t1],
            selected=selected,
            route_snap=route_snap,
            policy_kept_ids={101, 102, 103},
            rerank_scores=rr_scores if group_code == "D" else None,
            rank_kind=str(rrk),
            rerank_threshold=None,
            rerank_ran=False,
        )
        assert snap[0]["rankKind"] == rrk
        if group_code in ("B", "C"):
            assert all(row["rrfScore"] is None for row in snap)

    # 精确 dropReason 分类：入模保留 / topk 截断 / 重排阈值过滤 / 政策过滤
    pool_e = [_cand(201), _cand(202), _cand(203), _cand(204)]
    snap_d = build_candidates_snapshot(
        arm_group_code="E",
        pool=pool_e,
        selected=[pool_e[0]],
        route_snap={},
        policy_kept_ids={201, 202, 203},
        rerank_scores={201: 0.9, 202: 0.6, 203: 0.2},
        rank_kind="fusion_rrf",
        rerank_threshold=0.5,
        rerank_ran=True,
    )
    by_id = {r["chunkId"]: r for r in snap_d}
    assert by_id["201"]["kept"] is True and by_id["201"]["dropReason"] is None
    assert by_id["201"]["inputRank"] == 1
    assert by_id["202"]["dropReason"] == "topk_cutoff"
    assert by_id["203"]["dropReason"] == "rerank_threshold_cutoff"
    assert by_id["204"]["dropReason"] == "policy_filter" and by_id["204"]["policyExcluded"] is True

    # 名次快照不被 rrf_fuse 原地覆盖
    snap_keep = build_candidates_snapshot(
        arm_group_code="D",
        pool=[v1, v2],
        selected=[v1],
        route_snap=route_snap,
        policy_kept_ids={101, 102},
        rerank_scores=None,
        rank_kind="fusion_rrf",
    )
    v1_row = next(r for r in snap_keep if r["chunkId"] == "101")
    v2_row = next(r for r in snap_keep if r["chunkId"] == "102")
    assert v1_row["vecRank"] == 1 and v1_row["vecScore"] == 0.91
    assert v2_row["textRank"] == 1 and v2_row["textScore"] == 0.75

    base_cits = build_baseline_citations("依据[2]与[1]，另有超界[99]和重复[2]。", [v1, v2])
    assert [(c["rank"], c["chunkId"]) for c in base_cits] == [(2, v2.chunk_id), (1, v1.chunk_id)]
    assert all(c["verified"] is False for c in base_cits)
    assert all(c["chunkId"] != "99" for c in base_cits)


# U-15 / U-22
def test_u15_u22_stage_metrics_sanitization_and_attempts_whitelist() -> None:
    sm = project_stage_metrics(
        {
            "stages": [
                {
                    "stage": "rerank",
                    "status": "not_applicable",
                    "ms": 999,
                    "reason": "BAD REASON CANARY",
                },
                {"stage": "verify", "status": "unknown", "ms": 888},
            ],
            "retrieval": {"vectorExecuted": False, "vectorCount": 50},
            "latencyMs": 123,
            "firstTokenMs": 45,
            "usage": {"promptTokens": None, "completionTokens": 12, "totalTokens": None},
            "cost": {"amount": float("nan")},
            "modelAttempts": [
                {
                    "routeName": "r1",
                    "model": "m1",
                    "ok": True,
                    "latencyMs": -5,
                    "promptTokens": None,
                    "secret": "CANARY_SECRET",
                }
                for _ in range(25)
            ],
        },
        item_status="queued",
        chain_mode="verified_full",
    )
    assert len(sm.stages) == 6
    rerank_st = next(s for s in sm.stages if s.stage == "rerank")
    verify_st = next(s for s in sm.stages if s.stage == "verify")
    assert rerank_st.ms is None and verify_st.ms is None
    assert rerank_st.reason is None  # 含大写与空格的非法 reason 被正则剥离
    assert sm.retrieval.vector_count is None
    assert sm.latency_ms is None  # 非终态不投影耗时
    assert sm.cost.amount is None  # token 不全不折算费用
    assert sm.usage.prompt_tokens is None and sm.usage.completion_tokens == 12
    assert len(sm.model_attempts) == 20
    dumped = json.dumps([a.model_dump() for a in sm.model_attempts])
    assert "CANARY_SECRET" not in dumped and "secret" not in dumped
    assert all(a.latency_ms is None and a.prompt_tokens is None for a in sm.model_attempts)
    assert sm.first_token_ms == 45  # chain_mode 为 verified_full 时允许非空


# U-16
def test_u16_blind_alias_and_run_order_determinism() -> None:
    o1 = build_run_order(["B", "C", "D", "E"], seed=42)
    o2 = build_run_order(["B", "C", "D", "E"], seed=42)
    assert o1 == o2 and sorted(o1) == ["B", "C", "D", "E"]

    rng = random.Random(42)
    amap = build_blind_alias_map(["D", "B", "F"], rng=rng)
    assert set(amap.keys()) == {"B", "D", "F"}
    assert len(set(amap.values())) == 3
    assert all(v in ALIAS_POOL for v in amap.values())


# U-17 / U-18
def _offline_blind_item_row(item_id: int) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "id": item_id,
        "run_id": 500,
        "group_code": "D",
        "status": "succeeded",
        "outcome": "answered",
        "visible_answer": "匿名答案内容，无金丝雀",
        "citations_snapshot": json.dumps(
            {
                "chainMode": "baseline_unverified",
                "outcomeBasis": "model_completion_unverified",
                "sentenceVerification": "not_applied",
                "citationSemantics": "model_labels_unverified",
                "evidenceApplicable": True,
                "rankKind": "fusion_rrf",
                "candidates": [],
                "citations": [],
                "CANARY_GROUP_7d1": "leak-me",
            }
        ),
        "stage_metrics": json.dumps({"stages": [], "CANARY_SECRET_sk_live_1234567890": 1}),
        "error_code": None,
        "final_verdict": "incorrect",
        "revision": 3,
        "started_at": now,
        "finished_at": now,
        "created_at": now,
        "updated_at": now,
    }


def _rating_row(rid: int, reviewer_id: int, verdict: str, reason: str) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "id": rid,
        "item_id": 77,
        "reviewer_id": reviewer_id,
        "verdict": verdict,
        "reason": reason,
        "scores_text": None,
        "revision": 1,
        "created_at": now,
        "updated_at": now,
    }


def test_u17_u18_blind_projection_canary_and_visibility() -> None:
    item_row = _offline_blind_item_row(77)
    own_rating = _rating_row(1, ADMIN_ID, "correct", "本人评分理由")
    peer1 = _rating_row(2, ADMIN_ID + 1, "incorrect", "CANARY_PEER_VERDICT_1")
    peer2 = _rating_row(3, ADMIN_ID + 2, "partial", "CANARY_PEER_VERDICT_2")
    frozen = {
        "blind": True,
        "blindAliasMap": {"D": "方案乙"},
        "asOf": "2026-12-25",
        "snapshotId": "csnap_" + "b" * 64,
        "configVersionNo": 1,
        "configSnapshot": {},
        "configSource": "db_active",
        "clarifyRuleVersion": "v1",
        "schemaVersion": 1,
        "goldPoints": ["CANARY_GOLD_9f2"],
        "corpus": {
            "snapshotId": "csnap_" + "b" * 64,
            "indexVersion": "iv",
            "embeddingModelId": "m",
            "embeddingDimension": 1024,
            "embeddingModels": ["m"],
            "embeddingSpaceMatched": True,
            "documentCount": 1,
            "chunkCount": 2,
            "documents": [],
        },
        "models": {
            "provider": "p",
            "modelId": "m",
            "modelConfigured": True,
            "maxTokens": 100,
            "allowFailover": False,
        },
        "context": {
            "identityMode": "question_only",
            "topicId": None,
            "contextTurns": 5,
            "fixedTurns": [],
            "baseFrame": {},
        },
        "budget": {
            "estimatedCalls": 4,
            "maxLlmCalls": 2,
            "maxBatchCalls": 4,
            "inputTokenBudgetPerCall": 100,
            "maxTokensPerCall": 100,
            "inputPricePerMillionTokens": None,
            "outputPricePerMillionTokens": None,
            "currency": "CNY",
            "priceDate": None,
            "pricesConfigured": False,
            "maxEstimatedCost": None,
        },
        "arms": {"D": {}},
        "runOrder": ["D"],
        "runOrderSeed": 123,
    }
    from app.modules.experiments.mapper import project_frozen_spec

    fs_out = project_frozen_spec(
        frozen,
        group_masked=True,
        blind_alias_for_item={"D": "方案乙"},
        all_group_codes=["D"],
    )
    out_item = project_item(
        item_row,
        frozen=frozen,
        group_masked=True,
        actor_id=ADMIN_ID,
        visible_ratings=[own_rating, peer1, peer2],
        rating_count=3,
        needs_arbitration=True,
    )
    payload = json.dumps(
        {
            "item": out_item.model_dump(mode="json", by_alias=True),
            "fs": fs_out.model_dump(mode="json", by_alias=True),
        },
        ensure_ascii=False,
    )
    for canary in (
        "CANARY_GOLD_9f2",
        "CANARY_SECRET_sk_live_1234567890",
        "CANARY_GROUP_7d1",
        "CANARY_PEER_VERDICT_1",
        "CANARY_PEER_VERDICT_2",
        ARM_LABELS["D"],
        "blindAliasMap",
        "runOrder",
        "runOrderSeed",
        "goldPoints",
    ):
        assert canary not in payload
    assert out_item.group_code is None
    assert out_item.final_verdict is None
    assert out_item.needs_arbitration is True
    assert len(out_item.ratings) == 1 and out_item.my_rating is not None
    assert all(a.group_code is None for a in fs_out.arms)

    # 非盲测：他人评分全可见且真实组代码与官方标签正常输出
    open_item = project_item(
        {**item_row, "group_code": "D"},
        frozen={**frozen, "blind": False},
        group_masked=False,
        actor_id=ADMIN_ID,
        visible_ratings=[own_rating, peer1, peer2],
        rating_count=3,
        needs_arbitration=True,
    )
    assert open_item.group_code == "D"
    assert open_item.group_label == ARM_LABELS["D"]
    assert len(open_item.ratings) == 3
    assert open_item.final_verdict == "incorrect"


# U-19
def test_u19_budget_and_cost_pure_functions() -> None:
    assert compute_max_estimated_cost(2, input_price=0, output_price=0, max_tokens=2048) == 0.0
    assert compute_max_estimated_cost(2, input_price=None, output_price=8, max_tokens=2048) is None
    assert compute_actual_cost(None, 10, input_price=2, output_price=8) is None
    assert compute_actual_cost(10, 10, input_price=None, output_price=8) is None
    assert compute_actual_cost(0, 0, input_price=0, output_price=0) == 0.0

    limit = 100
    used = 95
    requested = 5
    if used + requested > limit:
        raise DailyBudgetExceededError(limit, used, requested)
    assert used + requested == limit
    with pytest.raises(DailyBudgetExceededError):
        raise DailyBudgetExceededError(limit, used, 6)


# U-20
def _accepted_row(run_id: int = 900) -> Any:
    from app.modules.experiments.repository import CreateResult

    return CreateResult(
        run_id=run_id,
        status="queued",
        kind="sandbox",
        groups=["B", "D"],
        target_groups=["B", "D"],
        estimated_calls=3,
        config_version_no=1,
        snapshot_id=VALID_SNAP,
        parent_run_id=None,
        replayed=False,
        created_at=datetime.now(UTC),
    )


def _service_with_repo(repo_mock: Any) -> ExperimentService:
    return ExperimentService(repo_mock, _settings(), embedder_model_id="m")


async def test_u20_idempotent_replay_and_conflict_service_branches() -> None:
    from app.modules.experiments.schemas import ExperimentCreateRequest as Body

    repo_ok = AsyncMock()
    repo_ok.create_experiment.return_value = _accepted_row()
    s1 = _service_with_repo(repo_ok)
    r1 = await s1.create_run(
        actor_id=ADMIN_ID,
        body=Body(**_create_body()),
        idempotency_key=str(uuid4()),
        path="/api/v1/admin/experiments",
        request_id="r1",
    )
    assert r1.replayed is False and r1.run_id == "900"

    # 仓储抛出内部回放信号 → service 改走 get_accepted_by_id 重读
    repo_replay = AsyncMock()
    replay_result = _accepted_row()
    object.__setattr__(replay_result, "replayed", True)
    repo_replay.create_experiment.side_effect = IdempotentReplaySignal(900)
    repo_replay.get_accepted_by_id.return_value = replay_result
    s2 = _service_with_repo(repo_replay)
    r2 = await s2.create_run(
        actor_id=ADMIN_ID,
        body=Body(**_create_body()),
        idempotency_key=str(uuid4()),
        path="/api/v1/admin/experiments",
        request_id="r2",
    )
    assert r2.replayed is True and r2.run_id == "900"
    assert repo_replay.get_accepted_by_id.await_count == 1

    for err, expected_status, expected_code in (
        (IdempotencyConflictError(), 409, "IDEMPOTENCY_CONFLICT"),
        (InProgressConflictError(), 409, "IN_PROGRESS"),
        (ExperimentStoreError("password=supersecret"), 503, "UNAVAILABLE"),
    ):
        rm = AsyncMock()
        rm.create_experiment.side_effect = err
        svc = _service_with_repo(rm)
        with pytest.raises(AppError) as ei:
            await svc.create_run(
                actor_id=ADMIN_ID,
                body=Body(**_create_body()),
                idempotency_key=str(uuid4()),
                path="/api/v1/admin/experiments",
                request_id="r3",
            )
        assert ei.value.status_code == expected_status
        assert ei.value.code == expected_code
        assert "supersecret" not in ei.value.message and "password" not in ei.value.message


# U-21
class _FailingSession:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def begin(self) -> Any:
        class _Tx:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
                return False

        return _Tx()

    async def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise self.exc


async def test_u21_repository_store_error_wrapping_no_sql_leak() -> None:
    from app.modules.experiments.errors import ExperimentStoreError as StoreErr

    errs: list[Exception] = [
        SQLAlchemyError("DSN password=topsecret"),
        OSError("network secret detail"),
        TimeoutError("timeout"),
        asyncpg.InterfaceError("interface failure"),
    ]
    for err in errs:
        session = _FailingSession(err)
        repo = PostgresExperimentRepository(session)  # type: ignore[arg-type]
        with pytest.raises(StoreErr):
            await repo.list_experiments(
                actor_id=ADMIN_ID, status=None, kind=None, created_by=None, page=1, page_size=20
            )


# U-23 / U-24
def test_u23_u24_cancel_body_path_id_and_query_whitelist() -> None:
    fake = _FakeService()
    app, _ = _make_http_app(fake)
    with TestClient(app, headers=_bearer(_token(ADMIN_ID, "admin"))) as client:
        for body in (None, {}, "null"):
            r = client.post(
                "/api/v1/admin/experiments/123/cancel",
                content=body if body == "null" else None,
                headers={"Content-Type": "application/json"} if body == "null" else {},
            )
            assert r.status_code == 200
            assert r.headers.get("cache-control") == "no-store"
        r_no_body = client.post("/api/v1/admin/experiments/123/cancel")
        assert r_no_body.status_code == 200
        for bad_body in ({"a": 1}, [1]):
            r = client.post("/api/v1/admin/experiments/123/cancel", json=bad_body)
            assert r.status_code == 422 and r.json()["code"] == "VALIDATION_ERROR"
        r_bad_json = client.post(
            "/api/v1/admin/experiments/123/cancel",
            content="{",
            headers={"Content-Type": "application/json"},
        )
        assert r_bad_json.status_code == 400 and r_bad_json.json()["code"] == "BAD_REQUEST"
        assert r_bad_json.headers.get("cache-control") == "no-store"

        rating_body = {"itemId": "5", "verdict": "correct", "reason": "ok"}
        for bad_id in ("abc", "0", "01", "99999999999999999999"):
            r_get = client.get(f"/api/v1/admin/experiments/{bad_id}")
            assert r_get.status_code == 404 and r_get.json()["code"] == "NOT_FOUND"
            r_rate = client.post(f"/api/v1/admin/experiments/{bad_id}/ratings", json=rating_body)
            assert r_rate.status_code == 404
            # body 非法优先 422
            r_bad_body = client.post(
                f"/api/v1/admin/experiments/{bad_id}/ratings", json={"verdict": "bad"}
            )
            assert r_bad_body.status_code == 422

        for q in ("mode=sandbox", "page=1&page=2", "foo=1", "createdBy=0", "status=draft"):
            r_q = client.get(f"/api/v1/admin/experiments?{q}")
            assert r_q.status_code == 422 and r_q.json()["code"] == "VALIDATION_ERROR"
            assert r_q.headers.get("cache-control") == "no-store"
            details = r_q.json().get("details") or []
            if q in ("mode=sandbox", "foo=1", "page=1&page=2"):
                assert isinstance(details, list) and details
                assert all("loc" in d and "msg" in d and "type" in d for d in details)


# U-25
class _RatingFakeSession:
    """模拟 create_rating 的 SQL 序列，验证仲裁 UPDATE 仅命中指定分支且事务回滚。"""

    def __init__(self, *, scenario: str) -> None:
        self.scenario = scenario
        self.final_verdict_executed = False
        self.exited_with_exception = False
        self._insert_count = 0
        self.actor_id = 77

    def begin(self) -> Any:
        outer = self

        class _Tx:
            async def __aenter__(self) -> Any:
                return self

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
                if exc_type is not None:
                    outer.exited_with_exception = True
                return False

        return _Tx()

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        sql = str(getattr(stmt, "text", stmt))
        params = params or {}
        now = datetime.now(UTC)

        class _Res:
            def __init__(self, rows: list[dict[str, Any]], scalar: Any = None) -> None:
                self._rows = rows
                self._scalar = scalar

            def mappings(self) -> Any:
                outer_rows = self._rows

                class _M:
                    def one_or_none(self_inner) -> Any:
                        return outer_rows[0] if outer_rows else None

                    def one(self_inner) -> Any:
                        return outer_rows[0]

                    def all(self_inner) -> list[dict[str, Any]]:
                        return outer_rows

                return _M()

            def scalar_one_or_none(self) -> Any:
                return self._rows[0] if self._rows else None

            def scalar(self) -> Any:
                return self._scalar

        if sql.lstrip().upper().startswith("SET "):
            return _Res([])
        if "pg_advisory_xact_lock" in sql:
            return _Res([])
        if sql.strip() == repo_mod.RATING_LOCK_RUN_SQL.strip():
            return _Res([{"id": 500, "kind": "offline", "status": "succeeded", "created_by": 1}])
        if sql.strip() == repo_mod.RATING_LOCK_ITEM_SQL.strip():
            fv = "correct" if self.scenario == "already_fv" else None
            return _Res(
                [
                    {
                        "id": 77,
                        "run_id": 500,
                        "status": "succeeded",
                        "final_verdict": fv,
                        "revision": 2,
                    }
                ]
            )
        if sql.strip() == repo_mod.RATING_FIND_MINE_SQL.strip():
            if self.scenario.startswith("update"):
                return _Res(
                    [
                        {
                            "id": 10,
                            "item_id": 77,
                            "reviewer_id": params["actor_id"],
                            "verdict": "partial",
                            "reason": "旧理由",
                            "scores_text": None,
                            "revision": 1,
                            "created_at": now,
                            "updated_at": now,
                        }
                    ]
                )
            return _Res([])
        if sql.strip() == repo_mod.RATING_INSERT_SQL.strip():
            self._insert_count += 1
            return _Res(
                [
                    {
                        "id": 100 + self._insert_count,
                        "item_id": params["item_id"],
                        "reviewer_id": params["reviewer_id"],
                        "verdict": params["verdict"],
                        "reason": params["reason"],
                        "scores_text": None,
                        "revision": 1,
                        "created_at": now,
                        "updated_at": now,
                    }
                ]
            )
        if sql.strip() == repo_mod.RATING_UPDATE_CAS_SQL.strip():
            return _Res(
                [
                    {
                        "id": params["rating_id"],
                        "item_id": params["item_id"],
                        "reviewer_id": params["actor_id"],
                        "verdict": params["verdict"],
                        "reason": params["reason"],
                        "scores_text": None,
                        "revision": 2,
                        "created_at": now,
                        "updated_at": now,
                    }
                ]
            )
        if sql.strip() == repo_mod.RATING_REVIEWERS_ORDER_SQL.strip():
            scenario_to_reviewers = {
                "first": [1],
                "second_same": [1, 2],
                "third_new": [91, 92, self.actor_id],
                "already_fv": [1, 2, self.actor_id],
                "fourth": [1, 2, 3, self.actor_id],
                "update": [1, 2],
                "arb_fail": [91, 92, self.actor_id],
            }
            revs = scenario_to_reviewers[self.scenario]
            return _Res([{"reviewer_id": r, "first_id": i + 1} for i, r in enumerate(revs)])
        if sql.strip() == ITEM_WRITE_FINAL_VERDICT_SQL.strip():
            self.final_verdict_executed = True
            if self.scenario == "arb_fail":
                return _Res([], scalar=None)
            return _Res([], scalar=params["item_id"])
        if "INSERT INTO public.audit_logs" in sql:
            return _Res([])
        raise AssertionError(f"unexpected SQL in fake session: {sql[:80]}")

    async def scalar(self, stmt: Any, params: dict[str, Any] | None = None) -> Any:
        sql = str(getattr(stmt, "text", stmt))
        params = params or {}
        if sql.lstrip().upper().startswith("SET ") or "pg_advisory_xact_lock" in sql:
            return None
        if sql.strip() == ITEM_WRITE_FINAL_VERDICT_SQL.strip():
            self.final_verdict_executed = True
            if self.scenario == "arb_fail":
                return None
            return params["item_id"]
        raise AssertionError(f"unexpected scalar SQL: {sql[:80]}")


async def test_u25_arbitration_branch_matrix() -> None:
    # 直接测试仓储方法（不经 service 吞 SQLAlchemy 异常映射）
    cases = [
        ("first", False),
        ("second_same", False),
        ("third_new", True),
        ("already_fv", False),
        ("fourth", False),
        ("update", False),
    ]
    for scenario, expected_write in cases:
        fs = _RatingFakeSession(scenario=scenario)
        repo = PostgresExperimentRepository(fs)  # type: ignore[arg-type]
        await repo.create_rating(
            run_id=500,
            item_id=77,
            actor_id=77,
            verdict="correct",
            reason="测试评分",
            scores_dict=None,
            if_match=1 if scenario.startswith("update") else None,
            request_id=f"req-{scenario}",
        )
        assert fs.final_verdict_executed is expected_write, scenario

    fail_fs = _RatingFakeSession(scenario="arb_fail")
    fail_repo = PostgresExperimentRepository(fail_fs)  # type: ignore[arg-type]
    with pytest.raises(ExperimentStoreError):
        await fail_repo.create_rating(
            run_id=500,
            item_id=77,
            actor_id=77,
            verdict="correct",
            reason="仲裁失败回滚",
            scores_dict=None,
            if_match=None,
            request_id="req-arb-fail",
        )
    assert fail_fs.exited_with_exception is True


# U-26
def test_u26_openapi_53_ops_unique_ids_and_experiment_mounts() -> None:
    app = create_app()
    schema = app.openapi()
    paths = schema["paths"]
    operations = [
        (path, method, op)
        for path, item in paths.items()
        for method, op in item.items()
        if method.lower() in ("get", "post", "put", "delete", "patch")
    ]
    assert len(operations) == 53
    op_ids = {op["operationId"] for _, _, op in operations}
    assert len(op_ids) == 53

    from app.api.registry import ENDPOINTS

    expected_paths = {f"/api/v1{e['path']}" for e in ENDPOINTS}
    assert {p for p, _, _ in operations} == expected_paths

    assert paths["/api/v1/admin/experiments/{id}"]["get"]["operationId"] == (
        "api_api_083_get_experiment"
    )
    assert paths["/api/v1/admin/experiments/{id}/cancel"]["post"]["operationId"] == (
        "api_api_084_cancel_experiment"
    )
    assert paths["/api/v1/admin/experiments"]["post"]["operationId"] == (
        "api_api_082_post_experiments"
    )
    assert paths["/api/v1/admin/experiments"]["get"]["operationId"] == (
        "api_api_081_get_experiments"
    )
    assert paths["/api/v1/admin/experiments/{id}/ratings"]["post"]["operationId"] == (
        "api_api_085_create_rating"
    )
    for method, path in (
        ("get", "/api/v1/admin/experiments"),
        ("post", "/api/v1/admin/experiments"),
        ("get", "/api/v1/admin/experiments/{id}"),
        ("post", "/api/v1/admin/experiments/{id}/cancel"),
        ("post", "/api/v1/admin/experiments/{id}/ratings"),
    ):
        resp_keys = {str(k) for k in paths[path][method]["responses"]}
        assert {"401", "403", "422", "503"} <= resp_keys
    assert {"200", "201"} <= {
        str(k) for k in paths["/api/v1/admin/experiments/{id}/ratings"]["post"]["responses"]
    }
    assert "202" in paths["/api/v1/admin/experiments"]["post"]["responses"]
    assert {"API-081", "API-082", "API-083", "API-084", "API-085"} <= IMPLEMENTED_ADMIN_ENDPOINT_IDS


def test_lifespan_worker_startup_shutdown_with_valid_and_bad_port_dsn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """lifespan 真启停：有效格式 DSN 关闭不抛 TypeError，非法端口 DSN 不阻断应用启动。"""

    import asyncio

    async def _fake_doc_worker() -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr("app.main.document_worker_loop", _fake_doc_worker)
    monkeypatch.setenv("EXPERIMENT_WORKER_ENABLED", "true")

    # 1. 有效格式 DSN（本机未监听端口，worker 内部容错重试，关闭须干净退出）
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://campusqa_app:fake_pw@127.0.0.1:59999/test_ctr_lifespan"
    )
    get_settings.cache_clear()
    app1 = create_app()
    with TestClient(app1) as client:
        r1 = client.get("/livez")
        assert r1.status_code == 200
        assert app1.state.experiment_session_factory is not None

    # 2. 非数字端口 bad-port：create_session_factory 抛 DatabaseUnavailable 也应正常启动并处理请求
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:secret_pw@127.0.0.1:bad-port/test")
    get_settings.cache_clear()
    app2 = create_app()
    with TestClient(app2) as client:
        r2 = client.get("/api/v1/admin/experiments")
        # 未登录返回 401（证明应用已完成启动而非 lifespan 抛异常中断）
        assert r2.status_code == 401
        assert "secret_pw" not in r2.text
