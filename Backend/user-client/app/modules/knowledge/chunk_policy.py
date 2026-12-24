"""API-030 块原文可用性与引用快照降级纯函数规则（零 IO、可离线穷举单测）。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from app.modules.knowledge.schemas import ChunkDetail, PolicyInfo
from app.modules.knowledge.visibility import DocumentVisibilityState, is_visible

if TYPE_CHECKING:
    from datetime import date

    from app.modules.knowledge.repository import ChunkSourceRow, CitationSnapshotRow

CITATION_RETENTION_DAYS = 365

StaleReason = Literal[
    "chunk_purged",
    "chunk_deleted",
    "document_unavailable",
    "version_superseded",
    "version_not_ready",
    "policy_out_of_date",
]


class ChunkNotFoundError(Exception):
    """知识块或引用上下文不存在、越权或不满足可见条件（由 service 转 404）。"""


def is_live_chunk(row: ChunkSourceRow, *, today: date) -> bool:
    """判断块是否属于当前线上可用原文（与 visibility.is_visible 规则一致且块未软删）。"""

    if row.is_deleted:
        return False
    state = DocumentVisibilityState(
        publish_status=row.publish_status,
        current_version=row.current_version,
        version_no=row.version_no,
        version_status=row.version_status,
        chunk_count=row.chunk_count,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
    )
    return is_visible(state, today=today)


def _section_text(section_title: str | None, fallback_title: str) -> str:
    cleaned = section_title.strip() if section_title else ""
    return cleaned if cleaned else fallback_title


def _verify_citation_binding(
    *,
    chunk_id: int,
    chunk: ChunkSourceRow | None,
    citation: CitationSnapshotRow,
) -> None:
    """核验引用快照与路径块 ID 的绑定关系，防错配与借快照探测其他块。"""

    if citation.chunk_id is not None:
        if citation.chunk_id != chunk_id:
            raise ChunkNotFoundError("引用与目标知识块不匹配")
        # 块外键与快照行文档归属必须一致，防脏数据把其他文档摘录挂到当前块。
        if chunk is not None and chunk.document_id != citation.document_id:
            raise ChunkNotFoundError("引用文档归属异常")
        return

    # chunk_id 已被外键 ON DELETE SET NULL 置空：只允许返回引用自身快照。
    # 若路径块号恰好在库中仍存在，则必须属于同一文档与同一版本，否则统一 404 不泄露存在性。
    if chunk is not None and (
        chunk.document_id != citation.document_id or chunk.version_no != citation.version_no
    ):
        raise ChunkNotFoundError("引用清理后路径块号指向其他版本内容")


def _stale_reason(
    chunk: ChunkSourceRow | None,
    citation: CitationSnapshotRow | None,
    *,
    today: date,
) -> StaleReason:
    if chunk is None:
        return "chunk_purged"
    if chunk.is_deleted:
        return "chunk_deleted"
    if chunk.publish_status != "published":
        return "document_unavailable"
    if chunk.current_version is None or chunk.current_version != chunk.version_no:
        return "version_superseded"
    if citation is not None and (
        chunk.document_id != citation.document_id or chunk.version_no != citation.version_no
    ):
        return "version_superseded"
    if chunk.version_status != "ready" or chunk.chunk_count <= 0:
        return "version_not_ready"
    return "policy_out_of_date"


def _to_policy(row: ChunkSourceRow) -> PolicyInfo:
    return PolicyInfo(
        policy_no=row.policy_no,
        issued_on=row.issued_on,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        audiences=list(row.audiences),
        grades=list(row.grades),
        campuses=list(row.campuses),
        source_url=row.source_url,
    )


def evaluate_chunk_detail(
    *,
    chunk_id: int,
    chunk: ChunkSourceRow | None,
    citation: CitationSnapshotRow | None,
    citation_requested: bool,
    today: date,
) -> ChunkDetail:
    """按第 4/5 节矩阵判定模式 A 原文或模式 B 快照；不可返回时抛 ChunkNotFoundError。"""

    if citation_requested and citation is None:
        raise ChunkNotFoundError("引用快照不存在或不可用于当前用户")
    if citation is not None:
        _verify_citation_binding(chunk_id=chunk_id, chunk=chunk, citation=citation)

    # 模式 A：当前线上可用原文，且引用上下文（若带）与块文档版本一致。
    if chunk is not None and is_live_chunk(chunk, today=today):
        if citation is None or (
            chunk.document_id == citation.document_id
            and chunk.version_no == citation.version_no
        ):
            cid_str = str(chunk.id)
            return ChunkDetail(
                chunk_id=cid_str,
                id=cid_str,
                document_id=str(chunk.document_id),
                version_no=chunk.version_no,
                chunk_index=chunk.chunk_index,
                doc_title=chunk.doc_title,
                section=_section_text(chunk.section_title, chunk.doc_title),
                page=chunk.page_no,
                page_end=chunk.page_end,
                content=chunk.content,
                excerpt=citation.excerpt if citation is not None else None,
                snapshot=False,
                content_source="chunk",
                stale=False,
                stale_reason=None,
                score=citation.score if citation is not None else None,
                current_version_no=chunk.current_version,
                policy=_to_policy(chunk),
            )

    # 模式 B：只有显式携带 citationId 且本人合法引用快照存在时才允许降级，绝不返回 chunks 表正文。
    if citation is None or not citation_requested:
        raise ChunkNotFoundError("知识块不存在或当前不可查看")

    reason = _stale_reason(chunk, citation, today=today)
    id_str = str(chunk.id) if chunk is not None else str(chunk_id)
    return ChunkDetail(
        chunk_id=id_str,
        id=id_str,
        document_id=str(citation.document_id),
        version_no=citation.version_no,
        chunk_index=chunk.chunk_index if chunk is not None else None,
        doc_title=citation.doc_title,
        section=_section_text(citation.section_title, citation.doc_title),
        page=citation.page_no,
        page_end=citation.page_end,
        content=citation.excerpt,
        excerpt=citation.excerpt,
        snapshot=True,
        content_source="citation_snapshot",
        stale=True,
        stale_reason=reason,
        score=citation.score,
        current_version_no=chunk.current_version if chunk is not None else None,
        policy=None,
    )
