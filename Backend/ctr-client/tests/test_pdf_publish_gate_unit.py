"""PR-B 无文本页发布门禁：compute_page_gate / _row_detail 四态与入参校验离线单测。"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.errors import AppError
from app.modules.documents import service
from app.modules.documents.schemas import PublishRequest

_CONFIRMED_AT = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)


def _report(no_text_pages: list[int] | None) -> dict[str, Any]:
    return {
        "layoutVersion": "pymupdf-xycut-v1",
        "parserEngine": "pymupdf",
        "pageCount": 7,
        "charCount": 100,
        "noTextPages": list(no_text_pages or []),
        "pages": [],
        "furnitureCount": 0,
        "furnitureCharCount": 0,
        "furnitureItems": [],
        "layoutFallback": False,
        "layoutFallbackPages": [],
    }


def _detail_row(
    report: Any = None,
    confirmed_at: datetime | None = None,
) -> dict[str, Any]:
    return {
        "id": 101,
        "title": "政策标题",
        "version_title": "政策候选稿",
        "dept_id": 1,
        "version_dept_id": 1,
        "topic_id": 2,
        "version_topic_id": 2,
        "uploaded_by": 3,
        "status": "ready",
        "publish_status": "draft",
        "version_no": 1,
        "current_version": None,
        "revision": 3,
        "created_at": _CONFIRMED_AT,
        "updated_at": _CONFIRMED_AT,
        "file_name": "a.pdf",
        "file_type": "pdf",
        "file_size": 100,
        "progress": 100,
        "stage": "ready",
        "error_code": None,
        "error_msg": None,
        "audiences": [],
        "grades": [],
        "campuses": [],
        "valid_from": date(2026, 1, 1),
        "valid_to": date(2027, 1, 1),
        "supersedes_id": None,
        "policy_no": None,
        "source_url": "https://www.dgut.edu.cn/p/1",
        "issued_on": date(2026, 1, 1),
        "chunk_count": 1,
        "version_issuer": "教务处",
        "issuer": "教务处",
        "version_doc_kind": "policy",
        "doc_kind": "policy",
        "page_report": report,
        "page_confirmed_at": confirmed_at,
    }


def test_compute_page_gate_four_states() -> None:
    compute = service.compute_page_gate
    assert compute(None, None) is None
    assert compute([1, 2], None) is None
    assert compute("123", None) is None
    assert compute(_report(None), None) == "clear"
    assert compute({"noTextPages": []}, None) == "clear"
    assert compute({"noTextPages": []}, _CONFIRMED_AT) == "clear"
    assert compute({}, None) == "clear"
    assert compute({"noTextPages": [2, 7]}, None) == "blocked_no_text_pages"
    assert compute({"noTextPages": [2, 7]}, _CONFIRMED_AT) == "confirmed"
    assert (
        compute(json.dumps({"noTextPages": [3]}), _CONFIRMED_AT)
        == "confirmed"
    )


def test_row_detail_maps_page_gate_and_alias() -> None:
    d_none = service._row_detail(_detail_row(None))
    assert d_none.page_gate is None
    assert d_none.model_dump(by_alias=True)["pageGate"] is None

    d_clear = service._row_detail(_detail_row(_report([])))
    assert d_clear.page_gate == "clear"
    assert d_clear.model_dump(by_alias=True)["pageGate"] == "clear"

    d_blocked = service._row_detail(_detail_row(_report([2]), None))
    assert d_blocked.page_gate == "blocked_no_text_pages"
    assert d_blocked.model_dump(by_alias=True)["pageGate"] == "blocked_no_text_pages"

    d_confirmed = service._row_detail(_detail_row(_report([2]), _CONFIRMED_AT))
    assert d_confirmed.page_gate == "confirmed"
    assert d_confirmed.model_dump(by_alias=True)["pageGate"] == "confirmed"


def test_publish_request_confirm_fields_optional_and_max_length() -> None:
    body = PublishRequest.model_validate({"versionNo": 1})
    assert body.confirm_no_text_pages is False
    assert body.confirm_reason is None

    body2 = PublishRequest.model_validate(
        {
            "versionNo": 2,
            "confirmNoTextPages": True,
            "confirmReason": "已核对第2页",
        }
    )
    assert body2.confirm_no_text_pages is True
    assert body2.confirm_reason == "已核对第2页"
    assert body2.model_dump(by_alias=True)["confirmNoTextPages"] is True
    assert body2.model_dump(by_alias=True)["confirmReason"] == "已核对第2页"

    with pytest.raises(ValidationError):
        PublishRequest.model_validate(
            {"versionNo": 1, "confirmNoTextPages": True, "confirmReason": "x" * 501}
        )


class _FakeConn:
    def __init__(self, version_row: dict[str, Any]) -> None:
        self.version_row = version_row
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.tx = SimpleNamespace(committed=False, rolled_back=False)
        conn_self = self

        class _Tx:
            async def __aenter__(self) -> None:
                return None

            async def __aexit__(self, exc_type, exc, tb) -> bool:
                conn_self.tx.committed = exc_type is None
                conn_self.tx.rolled_back = exc_type is not None
                return False

        self._tx_cls = _Tx

    def transaction(self) -> Any:
        return self._tx_cls()

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed.append((sql, args))
        return "OK"

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any]:
        if "FROM public.document_versions WHERE document_id" in sql:
            return self.version_row
        return {"total": 1, "embedded": 1, "nonempty": 1}

    async def fetchval(self, sql: str, *args: Any) -> int:
        return 4


def _version_row(report: Any, confirmed_at: datetime | None = None) -> dict[str, Any]:
    return {
        "id": 9001,
        "status": "ready",
        "chunk_count": 1,
        "file_type": "pdf",
        "preview_path": None,
        "page_report": json.dumps(report) if report is not None else None,
        "page_confirmed_at": confirmed_at,
        "doc_kind": "policy",
        "source_url": "https://www.dgut.edu.cn/p/1",
        "issued_on": date(2026, 1, 1),
        "valid_from": date(2026, 1, 1),
        "valid_to": date(2027, 1, 1),
        "title": "政策",
        "dept_id": 1,
        "topic_id": 2,
        "issuer": "教务处",
    }


def _patch_db(
    monkeypatch: pytest.MonkeyPatch,
    fake_conn: _FakeConn,
    detail_row: dict[str, Any],
    *,
    validate_error: AppError | None = None,
) -> None:
    @asynccontextmanager
    async def _fake_db(*args: Any, **kwargs: Any):
        yield fake_conn

    monkeypatch.setattr(service, "_db", _fake_db)
    monkeypatch.setattr(service, "_fetch_detail", AsyncMock(return_value=detail_row))
    monkeypatch.setattr(
        service, "load_active_model_id", AsyncMock(return_value="bge-m3")
    )
    if validate_error is not None:
        def _raise_validate(**kwargs: Any) -> None:
            raise validate_error

        monkeypatch.setattr(service, "validate_publish_metadata", _raise_validate)


@pytest.mark.parametrize("confirm_reason", [None, "", "   ", "\t\n "])
async def test_publish_confirm_reason_blank_raises_422_even_when_clean(
    monkeypatch: pytest.MonkeyPatch, confirm_reason: str | None
) -> None:
    fake = _FakeConn(_version_row(_report([])))
    detail = _detail_row(_report([]))
    _patch_db(monkeypatch, fake, detail)
    body = PublishRequest(
        versionNo=1, confirmNoTextPages=True, confirmReason=confirm_reason
    )
    with pytest.raises(AppError) as exc:
        await service.publish_document(
            document_id="101",
            body=body,
            actor_id=7,
            request_id="req-1",
            if_match="3",
        )
    assert exc.value.status_code == 422
    assert exc.value.code == "VALIDATION_ERROR"
    assert exc.value.details[0]["field"] == "confirmReason"
    assert fake.executed == []


async def test_publish_confirm_reason_stripped_length_over_500_raises_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeConn(_version_row(_report([])))
    detail = _detail_row(_report([]))
    _patch_db(monkeypatch, fake, detail)
    body = PublishRequest.model_construct(
        version_no=1,
        confirm_no_text_pages=True,
        confirm_reason=" " + "x" * 501 + " ",
    )
    with pytest.raises(AppError) as exc:
        await service.publish_document(
            document_id="101",
            body=body,
            actor_id=7,
            request_id="req-1",
            if_match="3",
        )
    assert exc.value.status_code == 422 and exc.value.code == "VALIDATION_ERROR"


async def test_publish_gate_blocked_409_and_confirm_writes_trimmed_reason_and_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeConn(_version_row(_report([2, 7])))
    detail = _detail_row(_report([2, 7]))
    _patch_db(monkeypatch, fake, detail)

    with pytest.raises(AppError) as exc:
        await service.publish_document(
            document_id="101",
            body=PublishRequest(versionNo=1),
            actor_id=7,
            request_id="req-block",
            if_match="3",
        )
    assert exc.value.status_code == 409 and exc.value.code == "NOT_READY"
    assert "2、7" in exc.value.message
    assert exc.value.details[0]["field"] == "confirmNoTextPages"

    out = await service.publish_document(
        document_id="101",
        body=PublishRequest(
            versionNo=1,
            scopeVerified=True,
            confirmNoTextPages=True,
            confirmReason="  已核对第2、7页  ",
        ),
        actor_id=7,
        request_id="req-ok",
        if_match="3",
    )
    assert out.publish_status == "published"
    updates = [e for e in fake.executed if "SET page_confirmed_by" in e[0]]
    assert len(updates) == 1
    assert updates[0][1] == (7, "已核对第2、7页", 9001)
    audits = [e for e in fake.executed if "INSERT INTO public.audit_logs" in e[0]]
    assert len(audits) == 2  # 确认审计 + 发布审计
    confirm_audit = [a for a in audits if a[1][1] == "document.publish.confirm_no_text_pages"]
    assert len(confirm_audit) == 1
    detail_json = json.loads(confirm_audit[0][1][4])
    assert detail_json["noTextPages"] == [2, 7]
    assert detail_json["confirmReason"] == "已核对第2、7页"


async def test_publish_gate_skips_update_when_already_confirmed_or_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_already = _FakeConn(_version_row(_report([2]), _CONFIRMED_AT))
    _patch_db(monkeypatch, fake_already, _detail_row(_report([2]), _CONFIRMED_AT))
    await service.publish_document(
        document_id="101",
        body=PublishRequest(versionNo=1, scopeVerified=True),
        actor_id=7,
        request_id="req-already",
        if_match="3",
    )
    assert all("SET page_confirmed_by" not in sql for sql, _ in fake_already.executed)
    assert not any(
        a[1][1] == "document.publish.confirm_no_text_pages"
        for a in fake_already.executed
        if "INSERT INTO public.audit_logs" in a[0]
    )

    fake_clean = _FakeConn(_version_row(_report([])))
    _patch_db(monkeypatch, fake_clean, _detail_row(_report([])))
    await service.publish_document(
        document_id="101",
        body=PublishRequest(versionNo=1, scopeVerified=True),
        actor_id=7,
        request_id="req-clean",
        if_match="3",
    )
    assert all("SET page_confirmed_by" not in sql for sql, _ in fake_clean.executed)
