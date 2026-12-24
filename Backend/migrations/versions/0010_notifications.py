"""G4-D 用户站内通知表（05 数据字典 notifications；纠错办结触发写入、本人查询与标已读）。"""

from alembic import op

revision = "0010_notifications"
down_revision = "0009_standard_questions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.notifications (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            event_key varchar(128) NOT NULL,
            category text NOT NULL DEFAULT 'correction_result',
            kind text NOT NULL DEFAULT 'correction_result',
            content varchar(300) NOT NULL,
            correction_id bigint REFERENCES public.corrections(id) ON DELETE SET NULL,
            read_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_notifications_user_event UNIQUE (user_id, event_key),
            CONSTRAINT ck_notifications_event_key CHECK (btrim(event_key) <> ''),
            CONSTRAINT ck_notifications_category CHECK (category = 'correction_result'),
            CONSTRAINT ck_notifications_kind CHECK (
                kind = 'correction_result' AND kind = category
            ),
            CONSTRAINT ck_notifications_content CHECK (
                char_length(btrim(content)) BETWEEN 1 AND 300
            ),
            CONSTRAINT ck_notifications_read_at CHECK (
                read_at IS NULL OR read_at >= created_at
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_notifications_user_created "
        "ON public.notifications (user_id, created_at DESC, id DESC)"
    )
    # 05 数据字典：未读列表对 read_at 为空的行按 (user_id, created_at DESC) 建部分索引。
    op.execute(
        "CREATE INDEX ix_notifications_unread_user_created "
        "ON public.notifications (user_id, created_at DESC) WHERE read_at IS NULL"
    )
    # 运行角色最小权限：只读、只改 read_at 列；不允许删除或修改归属/摘要/去重键。
    op.execute("GRANT SELECT ON public.notifications TO campusqa_app")
    op.execute("GRANT UPDATE (read_at) ON public.notifications TO campusqa_app")
    # 供后续纠错办结触发源（API-056）在同一事务内插入通知的列级权限：
    # 仅开放内容/归属/事件键/分类/外键六列，read_at、id、created_at 不可由 INSERT 指定。
    op.execute(
        "GRANT INSERT (user_id, event_key, category, content, correction_id, kind) "
        "ON public.notifications TO campusqa_app"
    )
    op.execute("GRANT USAGE ON SEQUENCE public.notifications_id_seq TO campusqa_app")


def downgrade() -> None:
    op.execute("DROP TABLE public.notifications")
