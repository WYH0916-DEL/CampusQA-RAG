"""chat_sessions、chat_messages、message_citations ORM 模型（与 0004_chat_core 迁移一致）。

users/topics 由平台迁移管理、不在共享 ORM 元数据内；DDL 唯一来源为 Alembic 迁移，
禁止以 metadata.create_all 代替迁移建表。
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from campusqa_shared.db.base import Base

OUTCOMES = ("answered", "partial", "clarify", "refused", "unsupported")
MESSAGE_STATUSES = ("streaming", "done", "error", "cancelled")


def _in_values(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{value}'" for value in values) + ")"


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="RESTRICT",
            name="fk_chat_sessions_user_id",
        ),
        CheckConstraint(
            "title <> '' AND title = btrim(title)",
            name="ck_chat_sessions_title",
        ),
        CheckConstraint("revision > 0", name="ck_chat_sessions_revision"),
        CheckConstraint(
            "(is_deleted = false AND deleted_at IS NULL) "
            "OR (is_deleted = true AND deleted_at IS NOT NULL AND deleted_at >= created_at)",
            name="ck_chat_sessions_deleted_at",
        ),
        Index(
            "ix_chat_sessions_user_list",
            "user_id",
            "is_deleted",
            text("is_pinned DESC"),
            text("updated_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_chat_sessions_title_trgm",
            text("title gin_trgm_ops"),
            postgresql_using="gin",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("'新会话'"))
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id"],
            ["chat_sessions.id"],
            ondelete="CASCADE",
            name="fk_chat_messages_session_id",
        ),
        ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
            ondelete="RESTRICT",
            name="fk_chat_messages_topic_id",
        ),
        ForeignKeyConstraint(
            ["faq_id"],
            ["faqs.id"],
            ondelete="RESTRICT",
            name="fk_chat_messages_faq_id",
        ),
        ForeignKeyConstraint(
            ["clarifies_message_id"],
            ["chat_messages.id"],
            ondelete="SET NULL",
            name="fk_chat_messages_clarifies_message",
        ),
        UniqueConstraint("session_id", "seq_no", name="uq_chat_messages_session_seq"),
        UniqueConstraint("session_id", "id", name="uq_chat_messages_session_id"),
        UniqueConstraint("reply_to", name="uq_chat_messages_reply_to"),
        ForeignKeyConstraint(
            ["session_id", "reply_to"],
            ["chat_messages.session_id", "chat_messages.id"],
            ondelete="CASCADE",
            deferrable=True,
            initially="DEFERRED",
            name="fk_chat_messages_reply_to_same_session",
        ),
        CheckConstraint(_in_values("role", ("user", "assistant")), name="ck_chat_messages_role"),
        CheckConstraint("seq_no > 0", name="ck_chat_messages_seq_no"),
        CheckConstraint(_in_values("status", MESSAGE_STATUSES), name="ck_chat_messages_status"),
        CheckConstraint(
            "outcome IS NULL OR " + _in_values("outcome", OUTCOMES),
            name="ck_chat_messages_outcome_values",
        ),
        CheckConstraint(
            "(role = 'user' AND reply_to IS NULL) OR (role = 'assistant' AND reply_to IS NOT NULL)",
            name="ck_chat_messages_reply_to_role",
        ),
        CheckConstraint(
            "(role = 'user' AND client_request_id IS NOT NULL "
            "AND client_request_id <> '' AND client_request_id = btrim(client_request_id)) "
            "OR (role = 'assistant' AND client_request_id IS NULL)",
            name="ck_chat_messages_client_request_role",
        ),
        CheckConstraint("role <> 'user' OR status = 'done'", name="ck_chat_messages_user_status"),
        CheckConstraint(
            "(outcome IS NOT NULL) = (role = 'assistant' AND status = 'done')",
            name="ck_chat_messages_outcome_status",
        ),
        CheckConstraint(
            "(status = 'error' AND error_code IS NOT NULL AND error_code ~ '^[A-Z][A-Z0-9_]*$') "
            "OR (status <> 'error' AND error_code IS NULL)",
            name="ck_chat_messages_error_code",
        ),
        CheckConstraint(
            "content ~ '[^[:space:]]' OR status IN ('streaming', 'error', 'cancelled')",
            name="ck_chat_messages_content",
        ),
        CheckConstraint(
            "jsonb_typeof(trace) = 'object' "
            "AND (frame IS NULL OR jsonb_typeof(frame) = 'object') "
            "AND (frame_effective IS NULL OR jsonb_typeof(frame_effective) = 'object')",
            name="ck_chat_messages_json_shapes",
        ),
        CheckConstraint(
            "(role = 'user' OR frame IS NULL) AND (role = 'assistant' OR frame_effective IS NULL)",
            name="ck_chat_messages_frame_roles",
        ),
        CheckConstraint(
            "role = 'user' OR standard_question_id IS NULL",
            name="ck_chat_messages_standard_question_role",
        ),
        CheckConstraint("role = 'assistant' OR faq_id IS NULL", name="ck_chat_messages_faq_role"),
        CheckConstraint("role = 'user' OR as_of IS NULL", name="ck_chat_messages_as_of_role"),
        CheckConstraint(
            "as_of IS NULL OR as_of <= (now() AT TIME ZONE 'Asia/Shanghai')::date",
            name="ck_chat_messages_as_of_not_future",
        ),
        CheckConstraint(
            "(latency_ms IS NULL OR latency_ms >= 0) "
            "AND (first_token_ms IS NULL OR first_token_ms >= 0) "
            "AND (latency_ms IS NULL OR first_token_ms IS NULL OR first_token_ms <= latency_ms)",
            name="ck_chat_messages_latency",
        ),
        CheckConstraint(
            "(role = 'assistant' AND status = 'streaming' AND finished_at IS NULL) "
            "OR (role = 'assistant' AND status <> 'streaming' "
            "AND finished_at IS NOT NULL AND finished_at >= created_at) "
            "OR (role = 'user' AND finished_at IS NULL)",
            name="ck_chat_messages_finished_at",
        ),
        Index(
            "uq_chat_messages_user_client_request",
            "session_id",
            "client_request_id",
            unique=True,
            postgresql_where=text("role = 'user' AND client_request_id IS NOT NULL"),
        ),
        Index(
            "uq_chat_messages_session_streaming",
            "session_id",
            unique=True,
            postgresql_where=text("status = 'streaming'"),
        ),
        Index(
            "ix_chat_messages_stale_streaming",
            "updated_at",
            "id",
            postgresql_where=text("status = 'streaming'"),
        ),
        Index(
            "ix_chat_messages_content_trgm",
            text("content gin_trgm_ops"),
            postgresql_using="gin",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    session_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    seq_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reply_to: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    client_request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    topic_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    standard_question_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    faq_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trace: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_token_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clarifies_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    as_of: Mapped[date | None] = mapped_column(Date, nullable=True)
    frame: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    frame_effective: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class MessageCitation(Base):
    __tablename__ = "message_citations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["message_id"],
            ["chat_messages.id"],
            ondelete="CASCADE",
            name="fk_message_citations_message_id",
        ),
        UniqueConstraint("message_id", "rank", name="uq_message_citations_rank"),
        CheckConstraint("document_id > 0", name="ck_message_citations_document_id"),
        CheckConstraint("version_no > 0", name="ck_message_citations_version_no"),
        CheckConstraint(
            "doc_title <> '' AND doc_title = btrim(doc_title)",
            name="ck_message_citations_doc_title",
        ),
        CheckConstraint(
            "section_title IS NULL OR section_title ~ '[^[:space:]]'",
            name="ck_message_citations_section_title",
        ),
        CheckConstraint(
            "(page_no IS NULL AND page_end IS NULL) "
            "OR (page_no IS NOT NULL AND page_no >= 1 "
            "AND (page_end IS NULL OR page_end >= page_no))",
            name="ck_message_citations_pages",
        ),
        CheckConstraint("excerpt <> ''", name="ck_message_citations_excerpt"),
        CheckConstraint("rank > 0", name="ck_message_citations_rank"),
        CheckConstraint(
            "score IS NULL OR (score > '-Infinity'::float8 AND score < 'Infinity'::float8)",
            name="ck_message_citations_score_finite",
        ),
        CheckConstraint(
            "doc_kind IS NULL OR doc_kind IN ('policy', 'guide', 'reference')",
            name="ck_message_citations_doc_kind",
        ),
        CheckConstraint(
            "issuer IS NULL OR (btrim(issuer) <> '' AND char_length(issuer) <= 200)",
            name="ck_message_citations_issuer",
        ),
        Index(
            "ix_message_citations_chunk_id",
            "chunk_id",
            postgresql_where=text("chunk_id IS NOT NULL"),
        ),
        Index("ix_message_citations_document_version", "document_id", "version_no"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chunk_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    document_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_title: Mapped[str] = mapped_column(String(255), nullable=False)
    section_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    score: Mapped[float | None] = mapped_column(Float(precision=53), nullable=True)
    doc_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    issuer: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


__all__ = ["ChatMessage", "ChatSession", "MessageCitation"]
