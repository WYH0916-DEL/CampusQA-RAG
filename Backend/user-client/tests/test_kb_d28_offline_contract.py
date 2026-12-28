"""D-28 引用快照 DTO/SQL 契约与 AC-D28-10 RAG 不按部门过滤架构守护（纯离线）。"""

from __future__ import annotations

from datetime import date

import pytest
from campusqa_shared.rag import retrieve as shared_retrieve
from campusqa_shared.rag.contracts import EvidenceCandidate
from pydantic import ValidationError

from app.modules.chat import ask_repository, repository
from app.modules.chat.schemas import CitationOut
from app.rag.turn import retrieve as turn_retrieve
from app.rag.turn.embeddings import hash_embed_text


def test_ac_d28_10_rag_base_filters_exclude_form_and_never_filter_dept() -> None:
    expected_filter = "v.doc_kind IN ('policy', 'guide', 'reference')"
    assert expected_filter in shared_retrieve._BASE_FILTERS
    assert turn_retrieve.vector_search is shared_retrieve.vector_search
    assert turn_retrieve.fulltext_search is shared_retrieve.fulltext_search

    assert "v.doc_kind" in shared_retrieve._SELECT_COLUMNS
    assert "v.issuer" in shared_retrieve._SELECT_COLUMNS

    vec_sql, _ = shared_retrieve._build_vector_query(
        query_vector=hash_embed_text("研究生学籍"),
        model_id="local-hash-v1",
        similarity_threshold=0.0,
        effective_date=date(2026, 12, 28),
    )
    ft_built = shared_retrieve._build_fulltext_query(
        query_text="研究生 学籍",
        effective_date=date(2026, 12, 28),
    )
    assert ft_built is not None
    ft_sql = ft_built[0]
    for sql in (vec_sql, ft_sql):
        assert expected_filter in sql
        assert "dept_id" not in sql
    assert all("dept_id" not in clause for clause in shared_retrieve._BASE_FILTERS)


def test_citation_out_defaults_alias_and_literal() -> None:
    base = {
        "rank": 1,
        "citationId": "10",
        "documentId": "20",
        "chunkId": "30",
        "versionNo": 1,
        "docTitle": "办法",
        "section": "第一条",
        "page": 1,
        "pageEnd": 1,
        "score": 0.5,
        "excerpt": "摘录",
    }
    default_out = CitationOut.model_validate(base)
    assert default_out.doc_kind == "policy" and default_out.issuer is None
    dumped = default_out.model_dump(mode="json", by_alias=True)
    assert dumped["docKind"] == "policy" and dumped["issuer"] is None

    explicit = CitationOut.model_validate(
        {**base, "docKind": "reference", "issuer": "研究生院"}
    )
    assert explicit.doc_kind == "reference" and explicit.issuer == "研究生院"

    with pytest.raises(ValidationError):
        CitationOut.model_validate({**base, "docKind": "form"})


def test_citation_from_row_maps_snapshot_and_null_fallback() -> None:
    row = {
        "id": 5,
        "message_id": 9,
        "chunk_id": 7,
        "document_id": 3,
        "version_no": 1,
        "doc_title": "学籍管理规定",
        "section_title": "第二条",
        "page_no": 2,
        "page_end": 2,
        "excerpt": "原文",
        "rank": 1,
        "score": 1.5,
        "doc_kind": None,
        "issuer": None,
    }
    legacy = repository.citation_from_row(row)
    assert legacy.doc_kind == "policy" and legacy.issuer is None

    full = repository.citation_from_row(
        {**row, "doc_kind": "reference", "issuer": "教育部"}
    )
    assert full.doc_kind == "reference" and full.issuer == "教育部"

    legacy_dict_without_keys = {k: v for k, v in row.items() if k not in {"doc_kind", "issuer"}}
    fallback = repository.citation_from_row(legacy_dict_without_keys)
    assert fallback.doc_kind == "policy" and fallback.issuer is None


def test_insert_citation_sql_and_candidate_mapping_carry_snapshot() -> None:
    sql = " ".join(ask_repository.INSERT_CITATION_SQL.split())
    assert "rank, score, doc_kind, issuer" in sql
    assert "$12, $13" in sql
    assert sql.count("doc_kind") >= 2 and sql.count("issuer") >= 2

    cand = EvidenceCandidate.from_row(
        {
            "chunk_id": 1,
            "document_id": 2,
            "version_no": 1,
            "doc_title": "办法",
            "section_title": None,
            "page_no": 1,
            "page_end": 1,
            "content": "正文",
            "policy_no": None,
            "audiences": [],
            "grades": [],
            "campuses": [],
            "topic_id": None,
            "vector_score": 0.8,
            "fulltext_score": None,
            "doc_kind": "guide",
            "issuer": "图书馆",
        }
    )
    assert cand.doc_kind == "guide" and cand.issuer == "图书馆"
