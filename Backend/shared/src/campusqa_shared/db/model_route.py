"model_routes 表 ORM 模型（与 Alembic 迁移保持一致）。"

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from campusqa_shared.db.base import Base
from campusqa_shared.model_route_rules import PROVIDER_WHITELIST

PROVIDER_CHECK_SQL = "provider IN ('" + "', '".join(sorted(PROVIDER_WHITELIST)) + "')"


class ModelRoute(Base):
    __tablename__ = "model_routes"
    __table_args__ = (
        UniqueConstraint("name", name="uq_model_routes_name"),
        CheckConstraint("revision > 0", name="ck_model_routes_revision_positive"),
        CheckConstraint("priority > 0", name="ck_model_routes_priority_positive"),
        CheckConstraint(
            "health_status IN ('unknown', 'healthy', 'unhealthy')",
            name="ck_model_routes_health_status",
        ),
        CheckConstraint(PROVIDER_CHECK_SQL, name="ck_model_routes_provider"),
        CheckConstraint(
            "api_key_ref ~ '^[A-Z_][A-Z0-9_]*$'",
            name="ck_model_routes_api_key_ref",
        ),
        CheckConstraint(
            "btrim(name) <> '' AND btrim(model_name) <> ''",
            name="ck_model_routes_text_nonempty",
        ),
        CheckConstraint(
            "btrim(base_url) <> '' AND position('?' in base_url) = 0 "
            "AND position('#' in base_url) = 0 AND position('@' in base_url) = 0",
            name="ck_model_routes_base_url_shape",
        ),
        Index(
            "uq_model_routes_enabled_priority",
            "priority",
            unique=True,
            postgresql_where=text("enabled = true"),
        ),
        Index("ix_model_routes_enabled_priority", "enabled", "priority"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    api_key_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    health_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'unknown'")
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
