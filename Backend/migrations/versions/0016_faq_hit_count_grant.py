"""Issue #115 FAQ 主链：最小列权限（仅 hit_count）授予运行角色。"""

from __future__ import annotations

from alembic import op

revision = "0016_faq_hit_count_grant"
down_revision = "0015_kb_domain_admission"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT UPDATE (hit_count) ON public.faqs TO campusqa_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (hit_count) ON public.faqs FROM campusqa_app")
