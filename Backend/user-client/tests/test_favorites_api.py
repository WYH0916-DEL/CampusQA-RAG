"""FR-U09 收藏模块离线契约与仓储语义测试（不依赖真实数据库）。"""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.deps import get_current_principal
from app.core.errors import AppError
from app.core.security import Principal
from app.main import create_app
from app.modules.favorites.repository import (
    FavoriteIdempotencyConflictError,
    FavoriteIdempotentTargetMissingError,
    FavoriteRecord,
    FavoriteStoreUnavailable,
    FavoriteTargetNotFoundError,
    FavoriteTargetNotReadyError,
    UnavailableFavoritesRepository,
    _document_visible,
)
from app.modules.favorites.router import get_favorites_repository
from app.modules.favorites.schemas import FavoriteCreate, FavoriteItem, TargetType
from app.modules.favorites.service import FavoritesService

BACKEND_DIR = Path(__file__).resolve().parents[2]
MIGRATION_PATH = BACKEND_DIR / "migrations" / "versions" / "0007_favorites.py"

ALICE = 900001
BOB = 900002


def _load_favorites_migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("migration_0007_favorites", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_favorites_migration_ddl_and_permissions() -> None:
    module = _load_favorites_migration()
    assert module.revision == "0007_favorites"
    assert module.down_revision == "0006_feedbacks_quality"

    class _Recorder:
        def __init__(self) -> None:
            self.sql: list[str] = []

        def execute(self, sql: object) -> None:
            self.sql.append(str(sql))

    rec_up = _Recorder()
    module.op = rec_up
    module.upgrade()
    upgrade_sql = "\n".join(rec_up.sql)
    assert (
        "CONSTRAINT uq_favorites_user_target UNIQUE (user_id, target_type, target_id)"
        in upgrade_sql
    )
    assert "target_type IN ('message', 'document')" in upgrade_sql
    assert "GRANT SELECT ON public.favorites TO campusqa_app" in upgrade_sql
    assert "GRANT INSERT (user_id, target_type, target_id)" in upgrade_sql
    assert "GRANT UPDATE (invalidated_at)" in upgrade_sql
    assert "GRANT DELETE ON public.favorites TO campusqa_app" in upgrade_sql
    assert "TRUNCATE" not in upgrade_sql
    assert "GRANT UPDATE ON public.favorites" not in upgrade_sql

    rec_down = _Recorder()
    module.op = rec_down
    module.downgrade()
    assert rec_down.sql == ["DROP TABLE public.favorites"]


def test_favorite_create_schema_validation() -> None:
    valid = FavoriteCreate(targetType="message", targetId="123")
    assert valid.target_type == "message" and valid.target_id == "123"

    for bad_payload in (
        {"targetType": "qa", "targetId": "1"},
        {"targetType": "message", "targetId": "0"},
        {"targetType": "message", "targetId": "-5"},
        {"targetType": "message", "targetId": "abc"},
        {"targetType": "message", "targetId": "123", "userId": "999"},
    ):
        with pytest.raises(ValidationError):
            FavoriteCreate.model_validate(bad_payload)


def test_favorite_item_invariants() -> None:
    now = datetime.now(UTC)
    base = {
        "id": "1",
        "targetType": "message",
        "targetId": "1001",
        "title": "问答",
        "createdAt": now,
    }
    ok_valid = FavoriteItem(
        **base, available=True, invalidatedAt=None, sessionId="55", summary="摘要"
    )
    assert ok_valid.invalidated_at is None

    ok_invalid = FavoriteItem(
        **{**base, "title": "已失效的问答收藏"},
        available=False,
        invalidatedAt=now,
        sessionId=None,
        summary=None,
    )
    assert ok_invalid.session_id is None and ok_invalid.summary is None

    with pytest.raises(ValidationError):
        FavoriteItem(**base, available=True, invalidatedAt=now, sessionId="55", summary="摘要")
    for bad_kwargs in (
        {"invalidatedAt": None, "summary": None, "sessionId": None},
        {"invalidatedAt": now, "summary": "已删答案正文", "sessionId": None},
        {"invalidatedAt": now, "summary": None, "sessionId": "55"},
    ):
        with pytest.raises(ValidationError):
            FavoriteItem(**base, available=False, **bad_kwargs)


def test_document_visible_boundary_rules() -> None:
    today = date(2026, 12, 24)
    assert _document_visible(
        publish_status="published",
        current_version=1,
        version_status="ready",
        chunk_count=3,
        valid_from=date(2026, 12, 24),
        valid_to=date(2026, 12, 24),
        today=today,
    )
    for overrides in (
        {"publish_status": "draft"},
        {"publish_status": "disabled"},
        {"publish_status": "deleted"},
        {"version_status": "processing"},
        {"chunk_count": 0},
        {"current_version": None},
        {"valid_from": date(2026, 12, 25)},
        {"valid_to": date(2026, 12, 23)},
    ):
        params: dict[str, Any] = {
            "publish_status": "published",
            "current_version": 1,
            "version_status": "ready",
            "chunk_count": 3,
            "valid_from": None,
            "valid_to": None,
            "today": today,
        }
        params.update(overrides)
        assert not _document_visible(**params)


class FakeFavoritesRepository:
    """内存仓储夹具，按与 PostgresFavoritesRepository 相同的规则模拟。"""

    def __init__(self) -> None:
        self.messages: dict[int, dict[str, Any]] = {
            1001: {
                "owner": ALICE,
                "deleted": False,
                "role": "assistant",
                "status": "done",
                "session_id": 7001,
                "question": "国家励志奖学金什么时候申请？",
                "answer": "按学年评审，秋季学期开学后启动申请。",
            },
            1002: {
                "owner": ALICE,
                "deleted": False,
                "role": "assistant",
                "status": "streaming",
                "session_id": 7001,
                "question": "还在生成的回答",
                "answer": "部分输出",
            },
            1003: {
                "owner": BOB,
                "deleted": False,
                "role": "assistant",
                "status": "done",
                "session_id": 7002,
                "question": "乙的秘密提问",
                "answer": "乙的秘密答案正文",
            },
            1004: {
                "owner": ALICE,
                "deleted": True,
                "role": "assistant",
                "status": "done",
                "session_id": 7003,
                "question": "已删会话提问正文",
                "answer": "已删会话答案正文",
            },
            1005: {
                "owner": ALICE,
                "deleted": False,
                "role": "user",
                "status": "done",
                "session_id": 7001,
                "question": "用户自己的提问",
                "answer": None,
            },
        }
        self.documents: dict[int, dict[str, Any]] = {
            2001: {"title": "本科生课程考核与缓考管理办法", "visible": True},
            2002: {"title": "乙未发布草稿制度", "visible": False},
            2003: {"title": "已停用制度", "visible": False},
        }
        self.rows: list[dict[str, Any]] = []
        self._next_id = 1
        self.idem: dict[tuple[int, str, str], dict[str, Any]] = {}
        self.add_audit_count = 0

    def _record(self, row: dict[str, Any], now: datetime) -> FavoriteRecord:
        available = False
        title = ""
        summary: str | None = None
        session_id: int | None = None
        if row["target_type"] == "message":
            msg = self.messages.get(int(row["target_id"]))
            if msg is not None and (
                msg["owner"] == row["user_id"]
                and not msg["deleted"]
                and msg["role"] == "assistant"
                and msg["status"] == "done"
            ):
                available = True
                title = str(msg["question"])
                summary = msg["answer"]
                session_id = int(msg["session_id"])
            else:
                title = "已失效的问答收藏"
        else:
            doc = self.documents.get(int(row["target_id"]))
            if doc is not None and doc["visible"] and row["invalidated_at"] is None:
                available = True
                title = str(doc["title"])
            elif doc is not None and doc["visible"] and row["invalidated_at"] is not None:
                available = True
                title = str(doc["title"])
            else:
                title = "已失效的文档收藏"
        invalid_at = None if available else (row["invalidated_at"] or now)
        if not available and row["invalidated_at"] is None:
            row["invalidated_at"] = now
        return FavoriteRecord(
            id=int(row["id"]),
            target_type=row["target_type"],
            target_id=int(row["target_id"]),
            title=title,
            available=available,
            invalidated_at=invalid_at,
            created_at=row["created_at"],
            session_id=session_id if available else None,
            summary=summary if available else None,
        )

    async def list_user_favorites(
        self,
        *,
        user_id: int,
        target_type: TargetType | None,
        keyword: str = "",
        target_ids: list[int] | None = None,
        page: int,
        page_size: int,
        today: date,
        now: datetime,
    ) -> tuple[list[FavoriteRecord], int]:
        matched = [
            row
            for row in self.rows
            if row["user_id"] == user_id
            and (target_type is None or row["target_type"] == target_type)
            and (target_ids is None or row["target_id"] in target_ids)
        ]
        matched.sort(key=lambda r: (r["created_at"], r["id"]), reverse=True)
        if keyword:
            matched = [row for row in matched if (item := self._record(row, now)).available
                       and keyword.lower() in f"{item.title} {item.summary or ''}".lower()]
        chunk = matched[(page - 1) * page_size : page * page_size]
        return [self._record(row, now) for row in chunk], len(matched)

    async def add_user_favorite(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        today: date,
        request_id: str,
    ) -> tuple[FavoriteRecord, bool]:
        now = datetime.now(UTC)
        if target_type == "message":
            msg = self.messages.get(target_id)
            if msg is None or msg["owner"] != user_id:
                raise FavoriteTargetNotFoundError("不存在")
            if msg["deleted"] or msg["role"] != "assistant" or msg["status"] != "done":
                raise FavoriteTargetNotReadyError("状态未就绪")
        else:
            doc = self.documents.get(target_id)
            if doc is None or not doc["visible"]:
                raise FavoriteTargetNotFoundError("不可见")

        for row in self.rows:
            if (
                row["user_id"] == user_id
                and row["target_type"] == target_type
                and int(row["target_id"]) == target_id
            ):
                row["invalidated_at"] = None
                return self._record(row, now), False

        row = {
            "id": self._next_id,
            "user_id": user_id,
            "target_type": target_type,
            "target_id": target_id,
            "invalidated_at": None,
            "created_at": now,
        }
        self._next_id += 1
        self.rows.append(row)
        return self._record(row, now), True

    async def add_user_favorite_idempotent(
        self,
        *,
        user_id: int,
        target_type: TargetType,
        target_id: int,
        idempotency_key: str,
        path: str,
        request_hash: str,
        today: date,
        now: datetime,
        request_id: str,
    ) -> tuple[int, FavoriteRecord]:
        entry_key = (user_id, path, idempotency_key)
        if entry_key in self.idem:
            entry = self.idem[entry_key]
            if entry["request_hash"] != request_hash:
                raise FavoriteIdempotencyConflictError("幂等键请求内容不一致")
            row = next(
                (
                    r
                    for r in self.rows
                    if r["id"] == entry["favorite_id"] and r["user_id"] == user_id
                ),
                None,
            )
            if row is None:
                raise FavoriteIdempotentTargetMissingError("原收藏关系已取消")
            return entry["status_code"], self._record(row, now)
        record, created = await self.add_user_favorite(
            user_id=user_id,
            target_type=target_type,
            target_id=target_id,
            today=today,
            request_id=request_id,
        )
        if created:
            self.add_audit_count += 1
        status_code = 201 if created else 200
        # 仅保留极简状态与资源引用（与 PG 回执 {statusCode, favoriteId} 对齐）
        self.idem[entry_key] = {
            "request_hash": request_hash,
            "status_code": status_code,
            "favorite_id": record.id,
        }
        return status_code, record

    async def remove_user_favorite(
        self,
        *,
        favorite_id: int,
        user_id: int,
        request_id: str,
    ) -> bool:
        for index, row in enumerate(self.rows):
            if row["id"] == favorite_id and row["user_id"] == user_id:
                self.rows.pop(index)
                return True
        return False


class _BrokenRepository(UnavailableFavoritesRepository):
    pass


@pytest.fixture
def fav_env() -> Iterator[tuple[TestClient, FakeFavoritesRepository, dict[str, int]]]:
    repo = FakeFavoritesRepository()
    app = create_app()
    state = {"uid": ALICE}
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject=str(state["uid"]),
        role="user",
        jti="offline-jti",
        exp=int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
    )
    app.dependency_overrides[get_favorites_repository] = lambda: repo
    with TestClient(app) as client:
        yield client, repo, state


def test_openapi_still_has_exactly_31_unique_operations() -> None:
    app = create_app()
    schema = app.openapi()
    operations = [
        op
        for methods in schema["paths"].values()
        for method, op in methods.items()
        if method in {"get", "post", "delete", "put", "patch"}
    ]
    assert len(operations) == 31
    operation_ids = [op["operationId"] for op in operations]
    assert len(set(operation_ids)) == 31
    assert "/api/v1/favorites" in schema["paths"]
    assert set(schema["paths"]["/api/v1/favorites"]) == {"get", "post"}
    assert set(schema["paths"]["/api/v1/favorites/{id}"]) == {"delete"}
    for method_schema in schema["paths"]["/api/v1/favorites"].values():
        assert "501" not in method_schema["responses"]


def test_endpoints_require_authentication_without_override() -> None:
    with TestClient(create_app()) as client:
        r1 = client.get("/api/v1/favorites")
        r2 = client.post(
            "/api/v1/favorites",
            json={"targetType": "message", "targetId": "1001"},
            headers={"Idempotency-Key": str(uuid4())},
        )
        r3 = client.delete("/api/v1/favorites/1")
        for response in (r1, r2, r3):
            assert response.status_code == 401, response.text
            assert response.json()["code"] == "AUTH_EXPIRED"


def test_post_201_then_duplicate_200_and_idempotency_replay(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, repo, _ = fav_env
    payload = {"targetType": "message", "targetId": "1001"}
    key1 = str(uuid4())
    first = client.post("/api/v1/favorites", json=payload, headers={"Idempotency-Key": key1})
    assert first.status_code == 201, first.text
    assert first.headers["cache-control"] == "no-store"
    item1 = first.json()
    assert item1["targetType"] == "message"
    assert item1["targetId"] == "1001"
    assert item1["available"] is True
    assert item1["invalidatedAt"] is None
    assert item1["sessionId"] == "7001"
    assert item1["summary"] == "按学年评审，秋季学期开学后启动申请。"

    # 同幂等键同体回放：仍 201，数据完全等价且不重复建行
    replay = client.post("/api/v1/favorites", json=payload, headers={"Idempotency-Key": key1})
    assert replay.status_code == 201 and replay.json() == item1
    assert len(repo.rows) == 1

    # 不同幂等键同目标重复 POST：返回原项 200，不取消、不新增行
    repeat = client.post(
        "/api/v1/favorites", json=payload, headers={"Idempotency-Key": str(uuid4())}
    )
    assert repeat.status_code == 200 and repeat.json()["id"] == item1["id"]
    assert len(repo.rows) == 1

    # 同幂等键异体：409 IDEMPOTENCY_CONFLICT
    conflict = client.post(
        "/api/v1/favorites",
        json={"targetType": "document", "targetId": "2001"},
        headers={"Idempotency-Key": key1},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"

    # AC-U09-02：同一数值 targetId 的 message 与 document 可同时收藏
    doc_same_numeric = dict(repo.documents)
    repo.documents[1001] = {"title": "编号相同的文档", "visible": True}
    same_id_doc = client.post(
        "/api/v1/favorites",
        json={"targetType": "document", "targetId": "1001"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert same_id_doc.status_code == 201
    assert same_id_doc.json()["targetType"] == "document"
    assert same_id_doc.json()["targetId"] == "1001"
    assert same_id_doc.json()["id"] != item1["id"]
    assert len(repo.rows) == 2
    repo.documents = doc_same_numeric


def test_idempotency_key_header_guards(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, _, _ = fav_env
    payload = {"targetType": "message", "targetId": "1001"}
    missing = client.post("/api/v1/favorites", json=payload)
    assert missing.status_code == 400 and missing.json()["code"] == "BAD_REQUEST"

    bad = client.post("/api/v1/favorites", json=payload, headers={"Idempotency-Key": "not-a-uuid"})
    assert bad.status_code == 400 and bad.json()["code"] == "BAD_REQUEST"

    duplicated = client.post(
        "/api/v1/favorites",
        content=json.dumps(payload),
        headers=[
            ("Content-Type", "application/json"),
            ("Idempotency-Key", str(uuid4())),
            ("Idempotency-Key", str(uuid4())),
        ],
    )
    assert duplicated.status_code == 400 and duplicated.json()["code"] == "BAD_REQUEST"


@pytest.mark.parametrize(
    ("body", "expected_status", "expected_code"),
    [
        ({"targetType": "message", "targetId": "1003"}, 404, "NOT_FOUND"),  # 乙的助手消息 ISO-15
        ({"targetType": "message", "targetId": "1002"}, 409, "MESSAGE_NOT_READY"),  # 流式未完成
        ({"targetType": "message", "targetId": "1005"}, 409, "MESSAGE_NOT_READY"),  # 非助手消息
        ({"targetType": "message", "targetId": "1004"}, 409, "MESSAGE_NOT_READY"),  # 已删会话
        ({"targetType": "message", "targetId": "9999"}, 404, "NOT_FOUND"),
        ({"targetType": "document", "targetId": "2002"}, 404, "NOT_FOUND"),  # 未发布草稿
        ({"targetType": "document", "targetId": "2003"}, 404, "NOT_FOUND"),  # 已停用文档
    ],
)
def test_post_target_boundaries_and_isolation(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
    body: dict[str, str],
    expected_status: int,
    expected_code: str,
) -> None:
    client, repo, _ = fav_env
    response = client.post(
        "/api/v1/favorites", json=body, headers={"Idempotency-Key": str(uuid4())}
    )
    assert response.status_code == expected_status, response.text
    assert response.json()["code"] == expected_code
    assert repo.rows == []


def test_body_and_query_validation_and_list_filter(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, _, _ = fav_env
    extra_field = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001", "userId": str(BOB)},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert extra_field.status_code == 422
    assert extra_field.json()["code"] == "VALIDATION_ERROR"

    client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    client.post(
        "/api/v1/favorites",
        json={"targetType": "document", "targetId": "2001"},
        headers={"Idempotency-Key": str(uuid4())},
    )

    all_items = client.get("/api/v1/favorites").json()
    assert all_items["total"] == 2 and all_items["page"] == 1 and all_items["pageSize"] == 20
    assert all_items["pageSize"] != 0

    only_docs = client.get("/api/v1/favorites", params={"targetType": "document"})
    assert only_docs.status_code == 200
    assert only_docs.headers["cache-control"] == "no-store"
    doc_body = only_docs.json()
    assert doc_body["total"] == 1
    assert all(row["targetType"] == "document" for row in doc_body["items"])

    for query in (
        "?userId=999",
        "?page=1&page=2",
        "?targetType=qa",
        "?page=0",
        "?pageSize=0",
        "?pageSize=101",
        "?page=abc",
    ):
        bad_query = client.get(f"/api/v1/favorites{query}")
        assert bad_query.status_code == 422, f"{query}: {bad_query.text}"
        assert bad_query.json()["code"] == "VALIDATION_ERROR"


def test_iso09_iso10_cross_account_isolation_and_cancel(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, repo, state = fav_env
    fav_a = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001"},
        headers={"Idempotency-Key": str(uuid4())},
    ).json()

    state["uid"] = BOB
    fav_b = client.post(
        "/api/v1/favorites",
        json={"targetType": "document", "targetId": "2001"},
        headers={"Idempotency-Key": str(uuid4())},
    ).json()
    list_b = client.get("/api/v1/favorites").json()
    assert list_b["total"] == 1
    assert all(row["id"] != fav_a["id"] for row in list_b["items"])

    # ISO-10：乙删甲的收藏 ID -> 404，甲的收藏不变
    cross_delete = client.delete(f"/api/v1/favorites/{fav_a['id']}")
    assert cross_delete.status_code == 404 and cross_delete.json()["code"] == "NOT_FOUND"
    assert len(repo.rows) == 2

    # ISO-09：甲列表只出现甲自己的记录，total 只计甲
    state["uid"] = ALICE
    list_a = client.get("/api/v1/favorites").json()
    assert list_a["total"] == 1
    assert [row["id"] for row in list_a["items"]] == [fav_a["id"]]

    # AC-U09-04：取消仅解除关系，原问答数据保留，后续列表不再显示；再删 404
    remove_own = client.delete(f"/api/v1/favorites/{fav_a['id']}")
    assert remove_own.status_code == 204 and remove_own.content == b""
    assert remove_own.headers["cache-control"] == "no-store"
    after = client.get("/api/v1/favorites").json()
    assert after["total"] == 0 and after["items"] == []
    assert repo.messages[1001]["answer"] == "按学年评审，秋季学期开学后启动申请。"
    assert client.delete(f"/api/v1/favorites/{fav_a['id']}").status_code == 404

    for bad_id in ("abc", "0", "-3", "999999999999999999999999"):
        bad_resp = client.delete(f"/api/v1/favorites/{bad_id}")
        assert bad_resp.status_code == 404 and bad_resp.json()["code"] == "NOT_FOUND"
    assert int(fav_b["id"]) in {row["id"] for row in repo.rows}


def test_iso16_invalidated_targets_return_placeholder_only(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, repo, _ = fav_env
    msg_fav = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001"},
        headers={"Idempotency-Key": str(uuid4())},
    ).json()
    doc_fav = client.post(
        "/api/v1/favorites",
        json={"targetType": "document", "targetId": "2001"},
        headers={"Idempotency-Key": str(uuid4())},
    ).json()

    # 模拟会话软删与文档停用
    repo.messages[1001]["deleted"] = True
    repo.documents[2001]["visible"] = False

    body = client.get("/api/v1/favorites").json()
    assert body["total"] == 2
    by_id = {row["id"]: row for row in body["items"]}
    for fid in (msg_fav["id"], doc_fav["id"]):
        row = by_id[fid]
        assert row["available"] is False
        assert row["invalidatedAt"] is not None
        assert row["summary"] is None
        assert row["sessionId"] is None
    raw_json = json.dumps(body, ensure_ascii=False)
    assert "国家励志奖学金什么时候申请" not in raw_json
    assert "按学年评审" not in raw_json
    assert "本科生课程考核与缓考管理办法" not in raw_json

    # 失效收藏页仍可取消
    cancel = client.delete(f"/api/v1/favorites/{doc_fav['id']}")
    assert cancel.status_code == 204


def test_storage_unavailable_maps_to_503() -> None:
    app = create_app()
    app.dependency_overrides[get_current_principal] = lambda: Principal(
        subject=str(ALICE),
        role="user",
        jti="offline-jti",
        exp=int((datetime.now(UTC) + timedelta(hours=1)).timestamp()),
    )
    app.dependency_overrides[get_favorites_repository] = lambda: UnavailableFavoritesRepository()
    with TestClient(app) as client:
        get_r = client.get("/api/v1/favorites")
        post_r = client.post(
            "/api/v1/favorites",
            json={"targetType": "message", "targetId": "1001"},
            headers={"Idempotency-Key": str(uuid4())},
        )
        del_r = client.delete("/api/v1/favorites/1")
    for response in (get_r, post_r, del_r):
        assert response.status_code == 503, response.text
        assert response.json()["code"] == "UNAVAILABLE"


def test_service_mapping_store_unavailable_unit() -> None:
    class _RaisingRepo(FakeFavoritesRepository):
        async def list_user_favorites(self, **kwargs):
            raise FavoriteStoreUnavailable("down")

        async def add_user_favorite(self, **kwargs):
            raise FavoriteStoreUnavailable("down")

        async def add_user_favorite_idempotent(self, **kwargs):
            raise FavoriteStoreUnavailable("down")

        async def remove_user_favorite(self, **kwargs):
            raise FavoriteStoreUnavailable("down")

    import asyncio

    service = FavoritesService(_RaisingRepo())
    for coro in (
        service.list_favorites(actor_id=ALICE, target_type=None, page=1, page_size=20),
        service.add_favorite_idempotent(
            actor_id=ALICE,
            target_type="message",
            target_id="1001",
            idempotency_key=str(uuid4()),
            path="/api/v1/favorites",
            request_id="r",
        ),
        service.remove_favorite(actor_id=ALICE, favorite_id="1", request_id="r"),
    ):
        with pytest.raises(AppError) as exc_info:
            asyncio.run(coro)
        assert exc_info.value.status_code == 503


def test_idempotent_replay_reassembles_visibility_and_cancel_does_not_resurrect(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, repo, _ = fav_env
    key = str(uuid4())
    first = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001"},
        headers={"Idempotency-Key": key},
    )
    assert first.status_code == 201
    assert first.json()["summary"] is not None

    # 幂等存储中只保存极简引用，不保存正文/摘要字段
    entry = next(iter(repo.idem.values()))
    assert set(entry) == {"request_hash", "status_code", "favorite_id"}

    # 目标会话软删后同键重放：按当前可见性返回失效占位，不吐旧摘要/会话号
    repo.messages[1001]["deleted"] = True
    replay = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001"},
        headers={"Idempotency-Key": key},
    )
    assert replay.status_code == 201, replay.text
    body = replay.json()
    assert body["id"] == first.json()["id"]
    assert body["available"] is False and body["invalidatedAt"] is not None
    assert body["summary"] is None and body["sessionId"] is None
    assert body["title"] == "已失效的问答收藏"
    assert "按学年评审" not in replay.text and "国家励志奖学金" not in replay.text
    assert len(repo.rows) == 1 and repo.add_audit_count == 1

    # 用户取消收藏后同键重放：返回 404 不复活已取消的关系、不重复写审计
    assert client.delete(f"/api/v1/favorites/{first.json()['id']}").status_code == 204
    after_cancel = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1001"},
        headers={"Idempotency-Key": key},
    )
    assert after_cancel.status_code == 404
    assert after_cancel.json()["code"] == "NOT_FOUND"
    assert repo.rows == [] and repo.add_audit_count == 1


def test_failed_idempotent_write_leaves_no_reservation_and_retries_cleanly(
    fav_env: tuple[TestClient, FakeFavoritesRepository, dict[str, int]],
) -> None:
    client, repo, _ = fav_env
    key = str(uuid4())
    # 1002 为 streaming 消息：业务校验 409 时预留与回执均不落库
    fail = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1002"},
        headers={"Idempotency-Key": key},
    )
    assert fail.status_code == 409 and fail.json()["code"] == "MESSAGE_NOT_READY"
    assert repo.idem == {} and repo.rows == [] and repo.add_audit_count == 0

    # 目标变为 done 后用同一幂等键重试成功，且只产生一次收藏与一次审计
    repo.messages[1002]["status"] = "done"
    ok = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1002"},
        headers={"Idempotency-Key": key},
    )
    assert ok.status_code == 201, ok.text
    again = client.post(
        "/api/v1/favorites",
        json={"targetType": "message", "targetId": "1002"},
        headers={"Idempotency-Key": key},
    )
    assert again.status_code == 201 and again.json() == ok.json()
    assert len(repo.rows) == 1 and repo.add_audit_count == 1
