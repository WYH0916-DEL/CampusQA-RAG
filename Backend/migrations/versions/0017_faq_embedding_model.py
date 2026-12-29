"""FAQ 语义匹配仅使用有明确来源的向量，旧向量保持未标记。"""

from alembic import op

revision = "0017_faq_embedding_model"
down_revision = "0016_faq_hit_count_grant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE public.faqs ADD COLUMN embedding_model varchar(100)")
    op.execute("GRANT UPDATE (embedding_model) ON public.faqs TO campusqa_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (embedding_model) ON public.faqs FROM campusqa_app")
    op.execute("ALTER TABLE public.faqs DROP COLUMN embedding_model")
