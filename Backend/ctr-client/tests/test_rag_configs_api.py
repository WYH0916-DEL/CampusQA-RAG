"""API-070/071 管理端 RAG 配置离线契约、七键校验、If-Match 与迁移 DDL 测试。"""

from __future__ import annotations

import importlib.util
import json
import re
import secrets
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from campusqa_platform.auth import AuthStore, User
from campusqa_platform.tokens import encode_access_token
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.modules.rag_configs.repository import (
    ConfigStoreError,
    SnapshotConflictError,
    SnapshotRecord,
)
from app.modules.rag_configs.router import get_rag_config_service
from app.modules.rag_configs.service import RagConfigService
from app.schemas.rag_config import RAG_CONFIG_KEYS, RagConfig

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
MIGRATION_PATH = BACKEND_DIR / "migrations" / "versions" / "0011_rag_configs.py"

BJ_TZ = timezone(timedelta(hours=8))
ADMIN_ID = 907001
PLAIN_ID = 907002
_TEST_SECRET = secrets.token_hex(32)


def _jwt(user_id: int, role: str) -> dict[str, str]:
    now = datetime.now(UTC).replace(microsecond=0)
    token = encode_access_token(
        user=User(id=user_id, username=f"u{user_id}", role=role, nickname="测试"),
        jti=uuid4(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        secret=_TEST_SECRET,
    )
    return {"Authorization": f"Bearer {token}"}


ADMIN_HEADERS = _jwt(ADMIN_ID, "admin")
USER_HEADERS = _jwt(PLAIN_ID, "user")


def _defaults() -> dict[str, Any]:
    return RagConfig().model_dump(by_alias=True)


class _MemoryRepo:
    """内存快照仓储替身：模拟激活行、历史行、乐观锁冲突与审计列表。"""

    def __init__(self, *, fail: bool = False, no_active: bool = False) -> None:
        self.fail = fail
        self.active: SnapshotRecord | None = (
            None
            if no_active
            else SnapshotRecord(
                row_id=1,
                version_no=1,
                values=_defaults(),
                change_reason="初始化默认 A07 配置快照",
                created_by=None,
                created_at=datetime(2026, 12, 24, 10, 0, tzinfo=BJ_TZ),
            )
        )
        self.max_version = 1
        self.audits: list[dict[str, Any]] = []
        self.save_calls: list[dict[str, Any]] = []
        self.get_calls = 0

    async def get_active_snapshot(self) -> SnapshotRecord | None:
        self.get_calls += 1
        if self.fail:
            raise ConfigStoreError("simulated outage with dsn")
        return self.active

    async def save_snapshot(
        self,
        *,
        expected_version_no: int,
        config: RagConfig,
        change_reason: str,
        actor_id: int,
        request_id: str,
        is_default_values: bool,
    ) -> SnapshotRecord:
        self.save_calls.append({"expected": expected_version_no, "actor_id": actor_id})
        if self.fail:
            raise ConfigStoreError("simulated outage with dsn")
        assert self.active is not None
        if self.active.version_no != expected_version_no:
            raise SnapshotConflictError(self.active.version_no)
        self.max_version += 1
        new_values = config.model_dump(by_alias=True)
        before = self.active.values
        saved = SnapshotRecord(
            row_id=self.max_version,
            version_no=self.max_version,
            values=new_values,
            change_reason=change_reason,
            created_by=actor_id,
            created_at=datetime(2026, 12, 24, 11, 0, tzinfo=BJ_TZ),
        )
        self.active = saved
        self.audits.append(
            {
                "versionNo": saved.version_no,
                "before": before,
                "after": new_values,
                "changeReason": change_reason,
                "resetToDefault": is_default_values,
            }
        )
        return saved


@pytest.fixture
def mem_repo() -> _MemoryRepo:
    return _MemoryRepo()


@pytest.fixture(autouse=True)
def rag_auth(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("JWT_SECRET", _TEST_SECRET)
    get_settings.cache_clear()
    original_store = getattr(app.state, "auth_store", None)
    store = AsyncMock(spec=AuthStore)

    def _resolve(uid: int, _jti: Any) -> User:
        role = "admin" if int(uid) == ADMIN_ID else "user"
        return User(id=int(uid), username=f"u{uid}", role=role, nickname="测试用户")

    store.resolve.side_effect = _resolve
    app.state.auth_store = store
    try:
        yield store
    finally:
        app.dependency_overrides.pop(get_rag_config_service, None)
        app.state.auth_store = original_store
        get_settings.cache_clear()


def _client(repo: _MemoryRepo) -> TestClient:
    service = RagConfigService(repo)
    app.dependency_overrides[get_rag_config_service] = lambda: service
    return TestClient(app)


def test_openapi_has_53_unique_operations_and_api_070_071_mounted() -> None:
    spec = app.openapi()
    ops = [
        (p, m, op)
        for p, item in spec["paths"].items()
        for m, op in item.items()
        if m in ("get", "post", "patch", "put", "delete")
    ]
    assert len(ops) == 53
    assert len({op["operationId"] for _, _, op in ops}) == 53
    for method in ("get", "put"):
        op = spec["paths"]["/api/v1/admin/rag-configs"][method]
        assert "501" not in op["responses"]
        for code in ("200", "401", "403", "422", "503"):
            assert code in op["responses"]


def test_auth_required_and_admin_only_for_get_and_put() -> None:
    repo = _MemoryRepo()
    client = _client(repo)
    for method in ("get", "put"):
        r401 = client.request(method, "/api/v1/admin/rag-configs")
        assert r401.status_code == 401 and r401.json()["code"] == "AUTH_EXPIRED"
        r403 = client.request(method, "/api/v1/admin/rag-configs", headers=USER_HEADERS)
        assert r403.status_code == 403 and r403.json()["code"] == "FORBIDDEN"
    assert repo.get_calls == 0 and repo.save_calls == []


@pytest.mark.parametrize("suffix", ["?page=1", "?versionNo=1", "?foo=bar&foo=bar"])
def test_unknown_or_duplicate_query_params_422(suffix: str) -> None:
    repo = _MemoryRepo()
    client = _client(repo)
    get_r = client.get(f"/api/v1/admin/rag-configs{suffix}", headers=ADMIN_HEADERS)
    assert get_r.status_code == 422
    put_r = client.put(
        f"/api/v1/admin/rag-configs{suffix}",
        json={"values": _defaults(), "changeReason": "参数"},
        headers={**ADMIN_HEADERS, "If-Match": "1"},
    )
    assert put_r.status_code == 422 and put_r.json()["code"] == "VALIDATION_ERROR"
    assert repo.save_calls == []


def test_get_returns_version_no_and_values_contract() -> None:
    repo = _MemoryRepo()
    resp = _client(repo).get("/api/v1/admin/rag-configs", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["versionNo"] == 1 and isinstance(body["versionNo"], int)
    assert set(body["values"].keys()) == set(RAG_CONFIG_KEYS)
    assert body["values"] == _defaults()
    assert body["createdBy"] is None
    assert body["changeReason"] == "初始化默认 A07 配置快照"
    assert body["createdAt"].endswith("+08:00")


def test_get_unavailable_or_missing_active_returns_503() -> None:
    assert (
        _client(_MemoryRepo(no_active=True))
        .get("/api/v1/admin/rag-configs", headers=ADMIN_HEADERS)
        .status_code
        == 503
    )
    fail_resp = _client(_MemoryRepo(fail=True)).get(
        "/api/v1/admin/rag-configs", headers=ADMIN_HEADERS
    )
    assert fail_resp.status_code == 503 and fail_resp.json()["code"] == "UNAVAILABLE"


@pytest.mark.parametrize(
    "headers_extra",
    [
        None,
        {"If-Match": "0"},
        {"If-Match": "-1"},
        {"If-Match": "abc"},
        {"If-Match": 'W/"1"'},
        {"If-Match": "2147483648"},
        {"If-Match": ""},
        {"If-Match": "1.5"},
    ],
)
def test_invalid_if_match_400_without_write(headers_extra: dict[str, str] | None) -> None:
    repo = _MemoryRepo()
    headers = dict(ADMIN_HEADERS)
    if headers_extra:
        headers.update(headers_extra)
    resp = _client(repo).put(
        "/api/v1/admin/rag-configs",
        json={"values": _defaults(), "changeReason": "参数"},
        headers=headers,
    )
    assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"
    assert repo.save_calls == []


def test_duplicate_if_match_header_400_without_write() -> None:
    repo = _MemoryRepo()
    client = _client(repo)
    hdrs = [("Authorization", ADMIN_HEADERS["Authorization"]), ("If-Match", "1"), ("If-Match", "1")]
    resp = client.put(
        "/api/v1/admin/rag-configs",
        json={"values": _defaults(), "changeReason": "参数"},
        headers=hdrs,
    )
    assert resp.status_code == 400 and resp.json()["code"] == "BAD_REQUEST"
    assert repo.save_calls == []


@pytest.mark.parametrize("if_match", ["1", 1])
def test_valid_put_creates_new_version_and_supports_quoted_or_bare_if_match(if_match: Any) -> None:
    repo = _MemoryRepo()
    vals = _defaults()
    vals["topK"] = 8
    resp = _client(repo).put(
        "/api/v1/admin/rag-configs",
        json={"values": vals, "changeReason": "  调整 TopK 到 8  "},
        headers={**ADMIN_HEADERS, "If-Match": str(if_match)},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    body = resp.json()
    assert body["versionNo"] == 2 and body["values"]["topK"] == 8
    assert body["changeReason"] == "调整 TopK 到 8" and body["createdBy"] == str(ADMIN_ID)
    assert repo.save_calls[0]["actor_id"] == ADMIN_ID


def _put(
    client: TestClient,
    body: Any,
    if_match: str = "1",
    raw_content: bytes | None = None,
) -> Any:
    headers = {**ADMIN_HEADERS, "If-Match": if_match}
    if raw_content is not None:
        headers["Content-Type"] = "application/json"
        return client.put("/api/v1/admin/rag-configs", content=raw_content, headers=headers)
    return client.put("/api/v1/admin/rag-configs", json=body, headers=headers)


@pytest.mark.parametrize(
    "payload",
    [
        {"values": {"topK": 5}, "changeReason": "缺其余六键"},
        {"values": {}, "changeReason": "空 values"},
        {"topK": 5, "changeReason": "扁平未包 values"},
        {"values": _defaults()},  # 缺 changeReason
        {"changeReason": "缺 values"},
        {**{"values": {**_defaults(), "fulltextTopK": 50}, "changeReason": "多内部键"}},
        {"values": {**_defaults(), "rrfK": 60}, "changeReason": "多 rrfK"},
        {"values": {**_defaults(), "clarifyRuleVersion": "v1"}, "changeReason": "多澄清规则键"},
        {"values": _defaults(), "changeReason": "多顶层键", "fulltextTopK": 50},
        {"values": {**_defaults(), "topK": 0}, "changeReason": "topK 越界下"},
        {"values": {**_defaults(), "topK": 21}, "changeReason": "topK 越界上"},
        {"values": {**_defaults(), "topK": 2.5}, "changeReason": "topK 非整数"},
        {"values": {**_defaults(), "topK": "5"}, "changeReason": "topK 字符串"},
        {"values": {**_defaults(), "topK": True}, "changeReason": "topK 布尔"},
        {"values": {**_defaults(), "contextTurns": -1}, "changeReason": "contextTurns 负"},
        {"values": {**_defaults(), "contextTurns": 11}, "changeReason": "contextTurns 超上"},
        {"values": {**_defaults(), "rerankEnabled": "true"}, "changeReason": "布尔传字符串"},
        {"values": {**_defaults(), "rerankEnabled": 1}, "changeReason": "布尔传整数"},
        {"values": {**_defaults(), "rerankEnabled": None}, "changeReason": "布尔传 null"},
        {"values": {**_defaults(), "similarityThreshold": -0.01}, "changeReason": "阈值小于 0"},
        {"values": {**_defaults(), "rerankThreshold": 1.01}, "changeReason": "重排阈值超 1"},
        {"values": {**_defaults(), "faqHitThreshold": 2}, "changeReason": "FAQ 阈值超 1"},
        {"values": {**_defaults(), "temperature": -0.1}, "changeReason": "温度负"},
        {"values": {**_defaults(), "temperature": 2.01}, "changeReason": "温度超 2"},
        {"values": {**_defaults(), "temperature": "0.5"}, "changeReason": "温度字符串"},
        {"values": _defaults(), "changeReason": ""},
        {"values": _defaults(), "changeReason": "   "},
        {"values": _defaults(), "changeReason": "原" * 301},
        {"values": _defaults(), "changeReason": "含\x00空字符"},
    ],
)
def test_invalid_body_or_seven_keys_422_without_partial_write(payload: dict[str, Any]) -> None:
    repo = _MemoryRepo()
    resp = _put(_client(repo), payload)
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == "VALIDATION_ERROR"
    assert repo.save_calls == [] and repo.active is not None and repo.active.version_no == 1
    assert repo.audits == []


@pytest.mark.parametrize("literal", [b"NaN", b"Infinity", b"-Infinity"])
def test_non_finite_float_json_literal_422(literal: bytes) -> None:
    repo = _MemoryRepo()
    body = json.dumps({"values": _defaults(), "changeReason": "非有限值"}).replace(
        '"temperature": 0.2', f'"temperature": {literal.decode()}'
    )
    resp = _put(_client(repo), None, raw_content=body.encode("utf-8"))
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"
    assert repo.save_calls == []


def test_if_match_conflict_409_keeps_snapshot_and_blocks_stale_replay() -> None:
    repo = _MemoryRepo()
    client = _client(repo)
    body1 = {"values": {**_defaults(), "topK": 7}, "changeReason": "第一次修改"}
    ok = _put(client, body1, if_match="1")
    assert ok.status_code == 200 and ok.json()["versionNo"] == 2

    # 使用过期 If-Match=1 重放旧请求体：必须 409，绝不覆盖新值也不新增审计
    conflict = _put(client, body1, if_match='"1"')
    assert conflict.status_code == 409 and conflict.json()["code"] == "REVISION_CONFLICT"
    current = client.get("/api/v1/admin/rag-configs", headers=ADMIN_HEADERS).json()
    assert current["versionNo"] == 2 and current["values"]["topK"] == 7
    assert len(repo.audits) == 1


def test_identical_values_and_restore_default_each_create_snapshot_and_audit() -> None:
    repo = _MemoryRepo()
    client = _client(repo)
    # 提交与当前完全相同的默认值：仍新建版本并留审计
    r1 = _put(client, {"values": _defaults(), "changeReason": "恢复默认值"}, if_match="1")
    assert r1.status_code == 200 and r1.json()["versionNo"] == 2
    assert len(repo.audits) == 1 and repo.audits[0]["resetToDefault"] is True

    # 改成非默认值
    r2 = _put(
        client,
        {"values": {**_defaults(), "topK": 9}, "changeReason": "临时调优"},
        if_match="2",
    )
    assert r2.status_code == 200 and r2.json()["values"]["topK"] == 9

    # 恢复默认：再写一条新快照与审计
    r3 = _put(client, {"values": _defaults(), "changeReason": "恢复默认值"}, if_match="3")
    assert r3.status_code == 200 and r3.json()["versionNo"] == 4
    assert r3.json()["values"] == _defaults()
    assert len(repo.audits) == 3 and repo.audits[-1]["resetToDefault"] is True


def test_store_failure_on_put_returns_503_and_no_forged_success() -> None:
    repo = _MemoryRepo(fail=True)
    resp = _put(_client(repo), {"values": _defaults(), "changeReason": "故障测试"})
    assert resp.status_code == 503 and resp.json()["code"] == "UNAVAILABLE"
    assert "dsn" not in resp.text


class _Recorder:
    def __init__(self) -> None:
        self.sql: list[str] = []

    def execute(self, sql: object) -> None:
        self.sql.append(str(sql))


def _load_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0011_rag_configs", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_offline_ddl_and_least_privilege_grants() -> None:
    module = _load_migration()
    assert module.revision == "0011_rag_configs"
    assert module.down_revision == "0010_notifications"

    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    assert script.get_heads() == ["0013_embedding_space_switch"]

    up = _Recorder()
    module.op = up
    module.upgrade()
    up_sql = "\n".join(up.sql)
    assert "CREATE TABLE public.rag_config_versions" in up_sql
    assert "CREATE TABLE public.rag_config_values" in up_sql
    assert "UNIQUE INDEX uq_rag_config_versions_active" in up_sql
    assert "WHERE is_active" in up_sql
    assert "campusqa_valid_rag_config_snapshot" in up_sql
    assert "trg_rag_config_versions_guard_update" in up_sql
    assert "GRANT UPDATE (is_active) ON public.rag_config_versions TO campusqa_app" in up_sql
    assert "GRANT SELECT ON public.rag_config_versions, public.rag_config_values" in up_sql
    assert not re.search(r"GRANT\s+[^;]*\b(DELETE|TRUNCATE|ALL PRIVILEGES)\b", up_sql, re.I)
    assert "SECURITY DEFINER" not in up_sql

    down = _Recorder()
    module.op = down
    module.downgrade()
    drop_table_pos = next(
        i for i, s in enumerate(down.sql) if "DROP TABLE" in s and "versions" in s
    )
    drop_func_pos = next(
        i for i, s in enumerate(down.sql) if "DROP FUNCTION" in s and "valid_rag" in s
    )
    assert drop_table_pos < drop_func_pos
