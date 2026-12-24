"""创建标准问题表与运行角色授权（G3-B / FR-U05 / FR-A06）。"""

from alembic import op

revision = "0009_standard_questions"
down_revision = "0008_knowledge_gaps"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.standard_questions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            topic_id bigint NOT NULL REFERENCES public.topics(id) ON DELETE RESTRICT,
            question varchar(500) NOT NULL,
            normalized_key text NOT NULL,
            enabled boolean NOT NULL DEFAULT false,
            sort_order integer NOT NULL DEFAULT 0,
            reviewed_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_standard_questions_normalized_key UNIQUE (normalized_key),
            CONSTRAINT ck_standard_questions_question CHECK (
                char_length(btrim(question)) BETWEEN 1 AND 500
            ),
            CONSTRAINT ck_standard_questions_normalized_key CHECK (
                btrim(normalized_key) <> ''
            ),
            CONSTRAINT ck_standard_questions_sort_order CHECK (sort_order >= 0),
            CONSTRAINT ck_standard_questions_revision CHECK (revision > 0),
            CONSTRAINT ck_standard_questions_enabled_review CHECK (
                enabled = false OR reviewed_by IS NOT NULL
            )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_standard_questions_enabled_topic_sort
        ON public.standard_questions (topic_id, sort_order, id)
        WHERE enabled = true
        """
    )
    op.execute(
        """
        ALTER TABLE public.chat_messages
            ADD CONSTRAINT fk_chat_messages_standard_question_id
            FOREIGN KEY (standard_question_id)
            REFERENCES public.standard_questions(id)
            ON DELETE RESTRICT
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_standard_questions_updated_at
        BEFORE UPDATE ON public.standard_questions
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.standard_questions TO campusqa_app")
    op.execute("GRANT USAGE, SELECT ON SEQUENCE public.standard_questions_id_seq TO campusqa_app")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE public.chat_messages "
        "DROP CONSTRAINT IF EXISTS fk_chat_messages_standard_question_id"
    )
    op.execute("DROP TABLE public.standard_questions")
