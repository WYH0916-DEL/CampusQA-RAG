"""G3-C 反馈投票、纠错补充与低质量标记底座（依赖会话消息表）。"""

from alembic import op

revision = "0006_feedbacks_quality"
down_revision = "0005_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.feedbacks (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            message_id bigint NOT NULL REFERENCES public.chat_messages(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            type text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_feedbacks_message_user UNIQUE (message_id, user_id),
            CONSTRAINT ck_feedbacks_type CHECK (type IN ('up', 'down'))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_feedbacks_created_type ON public.feedbacks (created_at DESC, type)"
    )
    op.execute(
        "CREATE INDEX ix_feedbacks_user_message ON public.feedbacks (user_id, message_id)"
    )
    op.execute(
        """
        CREATE TABLE public.corrections (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            message_id bigint NOT NULL REFERENCES public.chat_messages(id) ON DELETE CASCADE,
            user_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            kind text NOT NULL,
            content text NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            handled_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            handled_at timestamptz,
            resolution text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            revision integer NOT NULL DEFAULT 1,
            CONSTRAINT ck_corrections_kind CHECK (kind IN ('correction', 'supplement')),
            CONSTRAINT ck_corrections_content CHECK (
                char_length(btrim(content)) BETWEEN 1 AND 500
            ),
            CONSTRAINT ck_corrections_status CHECK (status IN ('pending', 'accepted', 'rejected')),
            CONSTRAINT ck_corrections_handling CHECK (
                (handled_by IS NULL AND handled_at IS NULL AND resolution IS NULL)
                OR (
                    status IN ('accepted', 'rejected') AND handled_by IS NOT NULL
                    AND handled_at IS NOT NULL AND btrim(coalesce(resolution, '')) <> ''
                )
            ),
            CONSTRAINT ck_corrections_revision CHECK (revision > 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_corrections_status_created "
        "ON public.corrections (status, created_at, id)"
    )
    op.execute(
        """
        CREATE TABLE public.quality_marks (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            message_id bigint NOT NULL REFERENCES public.chat_messages(id) ON DELETE CASCADE,
            admin_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            reason text NOT NULL,
            note text,
            status text NOT NULL DEFAULT 'open',
            resolved_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            resolved_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            revision integer NOT NULL DEFAULT 1,
            CONSTRAINT ck_quality_marks_reason CHECK (
                reason IN ('inaccurate', 'incomplete', 'off_topic', 'bad_citation')
            ),
            CONSTRAINT ck_quality_marks_status CHECK (status IN ('open', 'resolved')),
            CONSTRAINT ck_quality_marks_resolution CHECK (
                (status = 'open' AND resolved_by IS NULL AND resolved_at IS NULL)
                OR (
                    status = 'resolved' AND resolved_by IS NOT NULL
                    AND resolved_at IS NOT NULL AND resolved_at >= created_at
                )
            ),
            CONSTRAINT ck_quality_marks_note CHECK (note IS NULL OR char_length(note) <= 1000),
            CONSTRAINT ck_quality_marks_revision CHECK (revision > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_quality_marks_open_reason "
        "ON public.quality_marks (message_id, reason) WHERE status = 'open'"
    )
    op.execute(
        "CREATE INDEX ix_quality_marks_status_created "
        "ON public.quality_marks (status, created_at, id)"
    )
    for table in ("feedbacks", "corrections", "quality_marks"):
        op.execute(
            f"CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')"
        )
    op.execute(
        "GRANT SELECT ON public.feedbacks, public.corrections, public.quality_marks TO campusqa_app"
    )
    # 撤票是契约要求的物理删除该用户本人 feedback 行；仅开放此表的 DELETE，不授予 TRUNCATE。
    op.execute("GRANT INSERT, DELETE ON public.feedbacks TO campusqa_app")
    # 运行账号只可修改票型列；身份/消息外键列和创建时间不可改。
    op.execute("GRANT UPDATE (type) ON public.feedbacks TO campusqa_app")
    op.execute("GRANT USAGE ON SEQUENCE public.feedbacks_id_seq TO campusqa_app")
    # P1 纠错/标记写入后续由负责人接入；当前运行账号按任务需要授予 INSERT/UPDATE，
    # 不授予 DELETE/TRUNCATE。
    op.execute(
        "GRANT INSERT, UPDATE ON public.corrections, public.quality_marks TO campusqa_app"
    )
    op.execute(
        "GRANT USAGE ON SEQUENCE public.corrections_id_seq, public.quality_marks_id_seq "
        "TO campusqa_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.quality_marks")
    op.execute("DROP TABLE public.corrections")
    op.execute("DROP TABLE public.feedbacks")
