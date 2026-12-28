"""API-010 内部 RAG 轮次处理的数据契约与协作端口。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any, Protocol

from campusqa_shared.rag.config import RagConfig

CLARIFY_RULE_VERSION = "clarify-rules-v1"
PROMPT_VERSION = "campus-rag-prompt-v1"


class Outcome(StrEnum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    CLARIFY = "clarify"
    REFUSED = "refused"
    UNSUPPORTED = "unsupported"


@dataclass(slots=True)
class SemanticFrame:
    """语义帧：追问继承与条件清除的唯一操作对象（JSON 以 camelCase 存储）。"""

    topic_id: int | None = None
    matter: str | None = None
    audience: str | None = None
    grade: int | None = None
    campus: str | None = None
    as_of: str | None = None
    confirmed: dict[str, str] = field(default_factory=dict)
    pending: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    pending_choices: dict[str, list[str]] = field(default_factory=dict)
    topic_explicit: bool = False

    def to_dict(self, *, with_rule_version: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "topicId": self.topic_id,
            "matter": self.matter,
            "audience": self.audience,
            "grade": self.grade,
            "campus": self.campus,
            "asOf": self.as_of,
            "confirmed": dict(self.confirmed),
            "pending": list(self.pending),
            "unresolved": list(self.unresolved),
            "topicExplicit": self.topic_explicit,
        }
        if self.pending_choices:
            data["pendingChoices"] = {
                key: [str(choice) for choice in choices]
                for key, choices in self.pending_choices.items()
            }
        if with_rule_version:
            data["clarifyRuleVersion"] = CLARIFY_RULE_VERSION
        return data

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | str | None) -> SemanticFrame:
        import json

        if isinstance(raw, str):
            raw = json.loads(raw) if raw.strip() else None
        if not raw:
            return cls()
        grade_raw = raw.get("grade")
        topic_raw = raw.get("topicId")
        confirmed_raw = raw.get("confirmed")
        pending_raw = raw.get("pending")
        unresolved_raw = raw.get("unresolved")
        pending_choices_raw = raw.get("pendingChoices")
        return cls(
            topic_id=int(topic_raw) if topic_raw is not None else None,
            matter=str(raw["matter"]) if raw.get("matter") is not None else None,
            audience=(str(raw["audience"]) if raw.get("audience") is not None else None),
            grade=int(grade_raw) if grade_raw is not None else None,
            campus=str(raw["campus"]) if raw.get("campus") is not None else None,
            as_of=str(raw["asOf"]) if raw.get("asOf") is not None else None,
            confirmed=(
                {str(k): str(v) for k, v in confirmed_raw.items()}
                if isinstance(confirmed_raw, Mapping)
                else {}
            ),
            pending=[str(x) for x in pending_raw] if isinstance(pending_raw, list) else [],
            unresolved=(
                [str(x) for x in unresolved_raw] if isinstance(unresolved_raw, list) else []
            ),
            pending_choices=(
                {
                    str(key): [str(choice) for choice in choices]
                    for key, choices in pending_choices_raw.items()
                    if isinstance(choices, list)
                }
                if isinstance(pending_choices_raw, Mapping)
                else {}
            ),
            topic_explicit=bool(raw.get("topicExplicit", False)),
        )


@dataclass(slots=True)
class EvidenceCandidate:
    """参与召回、融合、重排与引用快照的候选证据块。"""

    chunk_id: int
    document_id: int
    version_no: int
    doc_title: str
    section_title: str | None
    page_no: int | None
    page_end: int | None
    content: str
    policy_no: str | None = None
    audiences: tuple[str, ...] = ()
    grades: tuple[int, ...] = ()
    campuses: tuple[str, ...] = ()
    topic_id: int | None = None
    vector_score: float | None = None
    fulltext_score: float | None = None
    vector_rank: int | None = None
    fulltext_rank: int | None = None
    rrf_score: float = 0.0
    rerank_score: float | None = None
    rerank_logit: float | None = None
    doc_kind: str = "policy"
    issuer: str | None = None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> EvidenceCandidate:
        audiences = tuple(str(x) for x in (row["audiences"] or ()))
        grades = tuple(int(x) for x in (row["grades"] or ()))
        campuses = tuple(str(x) for x in (row["campuses"] or ()))
        return cls(
            chunk_id=int(row["chunk_id"]),
            document_id=int(row["document_id"]),
            version_no=int(row["version_no"]),
            doc_title=str(row["doc_title"]),
            section_title=(str(row["section_title"]) if row["section_title"] is not None else None),
            page_no=int(row["page_no"]) if row["page_no"] is not None else None,
            page_end=int(row["page_end"]) if row["page_end"] is not None else None,
            content=str(row["content"]),
            policy_no=(str(row["policy_no"]) if row["policy_no"] is not None else None),
            audiences=audiences,
            grades=grades,
            campuses=campuses,
            topic_id=(int(row["topic_id"]) if row["topic_id"] is not None else None),
            vector_score=(float(row["vector_score"]) if row["vector_score"] is not None else None),
            fulltext_score=(
                float(row["fulltext_score"]) if row["fulltext_score"] is not None else None
            ),
            doc_kind=str(row.get("doc_kind") or "policy"),
            issuer=(str(row["issuer"]) if row.get("issuer") is not None else None),
        )

    def excerpt(self, max_chars: int = 240) -> str:
        text = "\n".join(
            " ".join(line.split()) for line in self.content.splitlines() if line.strip()
        )
        if not text:
            return self.doc_title[:max_chars] or "原文摘录"
        return text[:max_chars]


@dataclass(frozen=True, slots=True)
class RagConfigSnapshot:
    config: RagConfig
    version_no: int | None
    source: str


class EmbeddingPort(Protocol):
    model_id: str

    async def embed_query(self, text: str) -> list[float]:
        """返回查询向量；失败抛异常由上层按单路技术降级处理。"""
        ...


class RerankPort(Protocol):
    async def score_pairs(self, query: str, passages: Sequence[str]) -> list[float]:
        """返回与 passages 一一对应的原始 logit（未 sigmoid），失败抛异常。"""
        ...


@dataclass(frozen=True, slots=True)
class PolicyVerdict:
    allowed: bool
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ConflictVerdict:
    has_verifiable_conflict: bool
    details: str | None = None
    # 从 1 起算的证据编号及其对应原文，供受控回复按引用顺序展示。
    sources: tuple[tuple[int, str], ...] = ()


class PolicyJudgePort(Protocol):
    """供 7.2 政策适用性与冲突判定器替换的基础端口。"""

    def check_policy_conditions(
        self,
        *,
        meta: Mapping[str, Any],
        frame: SemanticFrame,
        on_date: date,
    ) -> PolicyVerdict: ...
