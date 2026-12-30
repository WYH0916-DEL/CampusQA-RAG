"""PR-A：document_versions 增加逐页 PDF 解析报告 page_report（仅一列，最小列权限）。"""

from __future__ import annotations

from alembic import op

revision = "0018_doc_page_report"
down_revision = "0017_faq_embedding_model"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.document_versions ADD COLUMN page_report jsonb NULL")
    # campusqa_migrate 为建表属主自带全权限；campusqa_app 按逐列最小授权补齐。
    op.execute(
        "GRANT SELECT (page_report), INSERT (page_report), UPDATE (page_report) "
        "ON public.document_versions TO campusqa_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE SELECT (page_report), INSERT (page_report), UPDATE (page_report) "
        "ON public.document_versions FROM campusqa_app"
    )
    op.execute("ALTER TABLE public.document_versions DROP COLUMN page_report")
