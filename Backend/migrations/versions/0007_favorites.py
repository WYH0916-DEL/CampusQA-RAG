"""G3-D 用户收藏表底座（依赖用户表；多态目标由应用层事务内校验）。"""

from alembic import op

revision = "0007_favorites"
down_revision = "0006_feedbacks_quality"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.favorites (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            target_type text NOT NULL,
            target_id bigint NOT NULL,
            invalidated_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_favorites_user_target UNIQUE (user_id, target_type, target_id),
            CONSTRAINT ck_favorites_target_type CHECK (target_type IN ('message', 'document')),
            CONSTRAINT ck_favorites_target_id CHECK (target_id > 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_favorites_user_created "
        "ON public.favorites (user_id, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_favorites_target ON public.favorites (target_type, target_id)"
    )
    op.execute(
        "CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.favorites "
        "FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')"
    )
    op.execute("GRANT SELECT ON public.favorites TO campusqa_app")
    op.execute(
        "GRANT INSERT (user_id, target_type, target_id) ON public.favorites TO campusqa_app"
    )
    # 运行账号只可维护失效标记列；归属与目标列创建后不可改。
    op.execute("GRANT UPDATE (invalidated_at) ON public.favorites TO campusqa_app")
    # 取消收藏只物理删除本人 favorites 关系行（不触碰原问答或文档），见基线 D-26；
    # 仅开放 favorites 的 DELETE，不授予 TRUNCATE。
    op.execute("GRANT DELETE ON public.favorites TO campusqa_app")
    op.execute("GRANT USAGE ON SEQUENCE public.favorites_id_seq TO campusqa_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.favorites")
