"""PR-B：document_versions 增加无文本页人工确认三列（逐列最小权限授权 campusqa_app）。"""

from __future__ import annotations

from alembic import op

revision = "0019_doc_page_confirm"
down_revision = "0018_doc_page_report"
branch_labels = None
depends_on = None

_COLUMNS = ("page_confirmed_by", "page_confirmed_at", "page_confirm_reason")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE public.document_versions "
        "ADD COLUMN page_confirmed_by bigint NULL, "
        "ADD COLUMN page_confirmed_at timestamptz NULL, "
        "ADD COLUMN page_confirm_reason text NULL"
    )
    for column in _COLUMNS:
        op.execute(
            f"GRANT SELECT ({column}), INSERT ({column}), UPDATE ({column}) "
            "ON public.document_versions TO campusqa_app"
        )


def downgrade() -> None:
    for column in _COLUMNS:
        op.execute(
            f"REVOKE SELECT ({column}), INSERT ({column}), UPDATE ({column}) "
            "ON public.document_versions FROM campusqa_app"
        )
    op.execute(
        "ALTER TABLE public.document_versions "
        "DROP COLUMN page_confirm_reason, "
        "DROP COLUMN page_confirmed_at, "
        "DROP COLUMN page_confirmed_by"
    )
