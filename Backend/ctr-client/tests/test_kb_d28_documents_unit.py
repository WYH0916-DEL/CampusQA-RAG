"""D-28 管理端元数据规范化与 §4.3 发布门禁死表纯函数离线测试。"""

from __future__ import annotations

import inspect
from datetime import date

import pytest
from pydantic import ValidationError

from app.core.errors import AppError
from app.modules.documents import service
from app.modules.documents.schemas import DocumentPatch, PublishRequest


def _field_names(exc: pytest.ExceptionInfo[AppError]) -> set[str]:
    assert exc.value.status_code == 422
    assert exc.value.code == "VALIDATION_ERROR"
    assert isinstance(exc.value.details, list) and exc.value.details
    return {str(item["field"]) for item in exc.value.details}


def test_normalize_issuer_rules() -> None:
    assert service.normalize_issuer(None) is None
    assert service.normalize_issuer("  研究生院、教务处  ") == "研究生院、教务处"
    assert len(service.normalize_issuer("x" * 200)) == 200
    for bad in ("", "   ", "\t  \n", "y" * 201):
        with pytest.raises(AppError) as exc:
            service.normalize_issuer(bad)
        assert _field_names(exc) == {"issuer"}


def test_normalize_doc_kind_rules() -> None:
    for kind in ("policy", "guide", "reference", "form"):
        assert service.normalize_doc_kind(kind) == kind
    for bad in ("", "policy ", "FORM", "manual"):
        with pytest.raises(AppError) as exc:
            service.normalize_doc_kind(bad)
        assert _field_names(exc) == {"docKind"}


def _gate(**overrides: object) -> None:
    args: dict[str, object] = {
        "doc_kind": "policy",
        "source_url": "https://www.dgut.edu.cn/notice/1",
        "issued_on": date(2026, 1, 10),
        "valid_from": date(2026, 1, 10),
        "valid_to": date(2027, 1, 9),
        "long_term_valid_confirmed": False,
        "scope_verified": True,
    }
    args.update(overrides)
    service.validate_publish_metadata(**args)  # type: ignore[arg-type]


def test_publish_gate_has_no_skip_switch_and_publish_request_defaults() -> None:
    params = set(inspect.signature(service.validate_publish_metadata).parameters)
    assert params == {
        "doc_kind",
        "source_url",
        "issued_on",
        "valid_from",
        "valid_to",
        "long_term_valid_confirmed",
        "scope_verified",
    }
    body = PublishRequest.model_validate({"versionNo": 1})
    assert body.long_term_valid_confirmed is False and body.scope_verified is False
    with pytest.raises(ValidationError):
        PublishRequest.model_validate({"versionNo": 1, "skipMetadataGate": True})


@pytest.mark.parametrize("kind", ["policy", "guide", "reference"])
def test_strict_gate_dead_table(kind: str) -> None:
    _gate(doc_kind=kind)
    _gate(
        doc_kind=kind,
        valid_to=None,
        long_term_valid_confirmed=True,
    )

    with pytest.raises(AppError) as exc:
        _gate(doc_kind=kind, source_url=None)
    assert "sourceUrl" in _field_names(exc)
    for bad_url in ("", "   ", "ftp://www.dgut.edu.cn/a", "https://", "not-a-url"):
        with pytest.raises(AppError) as exc:
            _gate(doc_kind=kind, source_url=bad_url)
        assert _field_names(exc) == {"sourceUrl"}

    with pytest.raises(AppError) as exc:
        _gate(doc_kind=kind, issued_on=None)
    assert _field_names(exc) == {"issuedOn"}

    with pytest.raises(AppError) as exc:
        _gate(doc_kind=kind, valid_to=None, long_term_valid_confirmed=False)
    assert _field_names(exc) == {"validTo"}

    with pytest.raises(AppError) as exc:
        _gate(doc_kind=kind, scope_verified=False)
    assert _field_names(exc) == {"scopeVerified"}


def test_form_gate_dead_table_exemptions() -> None:
    _gate(
        doc_kind="form",
        issued_on=None,
        valid_from=None,
        valid_to=None,
        long_term_valid_confirmed=False,
        scope_verified=True,
    )
    with pytest.raises(AppError) as exc:
        _gate(doc_kind="form", source_url=None, issued_on=None)
    assert _field_names(exc) == {"sourceUrl"}

    with pytest.raises(AppError) as exc:
        _gate(doc_kind="form", scope_verified=False, issued_on=None)
    assert _field_names(exc) == {"scopeVerified"}


def test_document_patch_accepts_d28_fields_and_tracks_set() -> None:
    body = DocumentPatch.model_validate({"issuer": "研究生院", "docKind": "form"})
    assert body.issuer == "研究生院" and body.doc_kind == "form"
    fields = body.model_dump(exclude_unset=True)
    assert "issuer" in fields and "doc_kind" in fields
