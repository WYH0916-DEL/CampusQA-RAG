"""FR-A11 知识缺口条目与发生记录（依赖会话消息、脱敏审计）。"""

from alembic import op

revision = "0008_knowledge_gaps"
down_revision = "0007_favorites"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.knowledge_gaps (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            topic_id bigint NOT NULL REFERENCES public.topics(id) ON DELETE RESTRICT,
            summary varchar(500) NOT NULL,
            normalized_key text NOT NULL,
            status text NOT NULL DEFAULT 'open',
            assigned_to bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            resolution text,
            verification jsonb,
            verified_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            verified_at timestamptz,
            closed_at timestamptz,
            claimed_at timestamptz,
            last_seen_at timestamptz NOT NULL DEFAULT now(),
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_knowledge_gaps_topic_key UNIQUE (topic_id, normalized_key),
            CONSTRAINT ck_knowledge_gaps_summary CHECK (btrim(summary) <> ''),
            CONSTRAINT ck_knowledge_gaps_key CHECK (btrim(normalized_key) <> ''),
            CONSTRAINT ck_knowledge_gaps_status CHECK (
                status IN ('open', 'working', 'verified', 'closed')
            ),
            CONSTRAINT ck_knowledge_gaps_verification CHECK (
                (status IN ('open', 'working')
                    AND verified_by IS NULL AND verified_at IS NULL AND verification IS NULL)
                OR (status IN ('verified', 'closed')
                    AND verified_by IS NOT NULL AND verified_at IS NOT NULL
                    AND verification IS NOT NULL AND jsonb_typeof(verification) = 'object')
            ),
            CONSTRAINT ck_knowledge_gaps_closed CHECK (
                (status = 'closed' AND closed_at IS NOT NULL)
                OR (status <> 'closed' AND closed_at IS NULL)
            ),
            CONSTRAINT ck_knowledge_gaps_revision CHECK (revision > 0)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_knowledge_gaps_status_seen "
        "ON public.knowledge_gaps (status, last_seen_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX ix_knowledge_gaps_topic ON public.knowledge_gaps (topic_id)"
    )
    op.execute(
        """
        CREATE TABLE public.gap_occurrences (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            gap_id bigint NOT NULL REFERENCES public.knowledge_gaps(id) ON DELETE CASCADE,
            message_id bigint NOT NULL REFERENCES public.chat_messages(id) ON DELETE CASCADE,
            reason text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_gap_occurrences_message_reason UNIQUE (gap_id, message_id, reason),
            CONSTRAINT ck_gap_occurrences_reason CHECK (
                reason IN ('refused', 'partial', 'down', 'correction', 'quality')
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_gap_occurrences_message ON public.gap_occurrences (message_id)"
    )
    op.execute(
        "CREATE INDEX ix_gap_occurrences_gap_created "
        "ON public.gap_occurrences (gap_id, created_at)"
    )
    op.execute(
        "CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.knowledge_gaps "
        "FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.knowledge_gaps TO campusqa_app")
    # 发生记录为只追加事实（T），运行账号不得 UPDATE/DELETE/TRUNCATE。
    op.execute("GRANT SELECT, INSERT ON public.gap_occurrences TO campusqa_app")
    op.execute(
        "GRANT USAGE ON SEQUENCE public.knowledge_gaps_id_seq, "
        "public.gap_occurrences_id_seq TO campusqa_app"
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.gap_occurrences")
    op.execute("DROP TABLE public.knowledge_gaps")
