"""Issue #115：FAQ 精确/近似匹配、引用块与安全回退纯单测。"""

from __future__ import annotations

import time
from datetime import date
from typing import Any

from app.core.config import Settings
from app.modules.chat import faq_matcher
from app.modules.chat.ask_service import ChatAskService, _StreamState
from app.rag.turn.contracts import EvidenceCandidate, SemanticFrame

TODAY = date(2026, 12, 29)
FAQ_ROW = {
    "id": 7,
    "revision": 1,
    "question": "缓考怎么申请？",
    "answer": "学生须在考试前提出申请并提交证明。[1]",
    "topic_id": 2,
    "document_id": 10,
    "version_no": 1,
    "chunk_ids": [101],
    "normalized_key": "缓考怎么申请",
    "has_embedding": True,
    "title": "缓考管理办法",
    "policy_no": None,
    "audiences": (),
    "grades": (),
    "campuses": (),
    "valid_from": None,
    "valid_to": None,
    "doc_kind": "policy",
    "issuer": None,
    "similarity": 0.95,
}
CHUNK_ROW = {
    "chunk_id": 101,
    "document_id": 10,
    "version_no": 1,
    "section_title": "第二条",
    "page_no": 1,
    "page_end": 1,
    "content": "学生须在考试前提出申请并提交证明。",
    "doc_title": "缓考管理办法",
    "policy_no": None,
    "audiences": (),
    "grades": (),
    "campuses": (),
    "topic_id": 2,
    "valid_from": None,
    "valid_to": None,
    "doc_kind": "policy",
    "issuer": None,
}


class _FakeConn:
    def __init__(self, exact: list[dict[str, Any]], semantic: list[dict[str, Any]]):
        self._exact = exact
        self._semantic = semantic

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        if "FROM public.chunks" in sql:
            return [CHUNK_ROW]
        if "normalized_key = $3" in sql:
            return self._exact
        if "similarity" in sql:
            threshold = float(args[3])
            return [row for row in self._semantic if row["similarity"] >= threshold]
        return []


class _FakeDb:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self._conn

    async def __aexit__(self, *_args: Any) -> None:
        return None


def _find(conn: _FakeConn, **kwargs: Any):
    return faq_matcher.find_faq_match(lambda: _FakeDb(conn), trace={}, **kwargs)


class _FakeEmbedder:
    model_id = "BAAI/bge-m3"

    async def embed_query(self, text: str) -> list[float]:
        return [0.01] * 1024


class _BrokenEmbedder:
    model_id = "BAAI/bge-m3"

    async def embed_query(self, text: str) -> list[float]:
        raise RuntimeError("embedding down")


async def test_faq_exact_match_returns_citations_and_trace() -> None:
    result = await _find(
        _FakeConn([FAQ_ROW], []),
        question="缓考怎么申请？",
        topic_id=2,
        frame=SemanticFrame(topic_id=2),
        today=TODAY,
        threshold=0.92,
        embedder=_FakeEmbedder(),
    )
    assert result is not None
    assert result.faq_id == 7
    assert result.match_type == "exact"
    assert result.trace["status"] == "hit"
    assert result.candidates[0].chunk_id == 101
    assert result.answer.endswith("[1]")


async def test_faq_semantic_match_consumes_threshold() -> None:
    result = await _find(
        _FakeConn([], [FAQ_ROW]),
        question="考试前怎么申请缓考",
        topic_id=2,
        frame=SemanticFrame(topic_id=2),
        today=TODAY,
        threshold=0.92,
        embedder=_FakeEmbedder(),
    )
    assert result is not None
    assert result.match_type == "semantic"
    assert result.score == 0.95
    assert result.trace["semantic"] == "hit"


async def test_faq_semantic_embedding_failure_falls_back_without_raising() -> None:
    result = await _find(
        _FakeConn([], [FAQ_ROW]),
        question="在吗",
        topic_id=None,
        frame=SemanticFrame(),
        today=TODAY,
        threshold=0.92,
        embedder=_BrokenEmbedder(),
    )
    assert result is None


def test_faq_guard_falls_back_when_number_is_not_in_evidence() -> None:
    service = ChatAskService(Settings())
    state = _StreamState(start_monotonic=time.monotonic(), last_touch_monotonic=time.monotonic())
    result = faq_matcher.FaqMatchResult(
        faq_id=7,
        answer="申请费用为 100 元。[1]",
        candidates=[
            EvidenceCandidate(
                chunk_id=101,
                document_id=10,
                version_no=1,
                doc_title="缓考管理办法",
                section_title="第二条",
                page_no=1,
                page_end=1,
                content="申请费用为 200 元。",
            )
        ],
        match_type="exact",
        score=1.0,
        trace={"status": "hit"},
    )
    state.trace_parts["faqMatch"] = dict(result.trace)
    assert service._faq_allowed(result, state) is False
    assert state.trace_parts["faqMatch"]["status"] == "fallback"
    assert state.trace_parts["faqMatch"]["guard"] == "unsupported_number"

async def test_ambiguous_exact_match_must_not_select_by_update_time() -> None:
    result = await _find(
        _FakeConn([FAQ_ROW, {**FAQ_ROW, "id": 8}], []),
        question=FAQ_ROW["question"],
        topic_id=2,
        frame=SemanticFrame(topic_id=2),
        today=TODAY,
        threshold=0.92,
        embedder=_FakeEmbedder(),
    )
    assert result is None


async def test_semantic_tie_must_not_select_by_id() -> None:
    result = await _find(
        _FakeConn([], [FAQ_ROW, {**FAQ_ROW, "id": 8}]),
        question="考试前怎么申请缓考",
        topic_id=2,
        frame=SemanticFrame(topic_id=2),
        today=TODAY,
        threshold=0.92,
        embedder=_FakeEmbedder(),
    )
    assert result is None


def test_faq_cannot_borrow_another_sentence_citation() -> None:
    service = ChatAskService(Settings())
    state = _StreamState(start_monotonic=time.monotonic(), last_touch_monotonic=time.monotonic())
    result = faq_matcher.FaqMatchResult(
        faq_id=7,
        answer="申请费用为 100 元。[2]申请费用为 200 元。[1]",
        candidates=[
            EvidenceCandidate(
                chunk_id=101 + index,
                document_id=10,
                version_no=1,
                doc_title="测试",
                section_title=None,
                page_no=1,
                page_end=1,
                content=f"申请费用为 {amount} 元。",
            )
            for index, amount in enumerate((100, 200))
        ],
        match_type="exact",
        score=1.0,
        trace={"status": "hit"},
    )
    assert not service._faq_allowed(result, state)
    assert state.trace_parts["faqMatch"]["guard"] == "unsupported_number"
    result.answer = "申请费用为 100 元。申请费用为 200 元。[1][2]"
    assert not service._faq_allowed(result, state)
    assert state.trace_parts["faqMatch"]["guard"] == "missing_label"
    result.answer = "申请费用为 100 元。[1]申请费用为 200 元。[2]"
    assert service._faq_allowed(result, state)

def test_text_facts_require_their_own_citation() -> None:
    service = ChatAskService(Settings())
    state = _StreamState(start_monotonic=time.monotonic(), last_touch_monotonic=time.monotonic())
    facts = ("材料交到教务处。", "证件由图书馆发放。")
    result = faq_matcher.FaqMatchResult(
        faq_id=7,
        answer=f"{facts[0]}[2]{facts[1]}[1]",
        candidates=[
            EvidenceCandidate(
                chunk_id=101 + index, document_id=10, version_no=1, doc_title="测试",
                section_title=None, page_no=1, page_end=1, content=fact,
            )
            for index, fact in enumerate(facts)
        ],
        match_type="exact",
        score=1.0,
        trace={"status": "hit"},
    )
    assert not service._faq_allowed(result, state)
    assert state.trace_parts["faqMatch"]["guard"] == "unsupported_text"
    assert not state.verified_parts and not state.ordered_chunks
    result.answer = f"{facts[0]}[1]{facts[1]}[2]"
    assert service._faq_allowed(result, state)
