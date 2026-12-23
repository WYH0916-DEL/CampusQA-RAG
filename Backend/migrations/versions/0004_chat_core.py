"""新增会话、消息与引用快照核心表（G3 问答底座，0004_chat_core）。"""

from alembic import op

revision = "0004_chat_core"
down_revision = "0003_operation_records"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")

    op.execute(
        """
        CREATE TABLE public.chat_sessions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id bigint NOT NULL,
            title varchar(120) NOT NULL DEFAULT '新会话',
            is_pinned boolean NOT NULL DEFAULT false,
            is_deleted boolean NOT NULL DEFAULT false,
            deleted_at timestamptz,
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_chat_sessions_user_id FOREIGN KEY (user_id)
                REFERENCES public.users(id) ON DELETE RESTRICT,
            CONSTRAINT ck_chat_sessions_title CHECK (
                title <> '' AND title = btrim(title)
            ),
            CONSTRAINT ck_chat_sessions_revision CHECK (revision > 0),
            CONSTRAINT ck_chat_sessions_deleted_at CHECK (
                (is_deleted = false AND deleted_at IS NULL)
                OR (is_deleted = true AND deleted_at IS NOT NULL
                    AND deleted_at >= created_at)
            )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_chat_sessions_user_list ON public.chat_sessions
            (user_id, is_deleted, is_pinned DESC, updated_at DESC, id DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX ix_chat_sessions_title_trgm ON public.chat_sessions
            USING gin (title gin_trgm_ops)
        """
    )

    op.execute(
        """
        CREATE TABLE public.chat_messages (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            session_id bigint NOT NULL,
            role text NOT NULL,
            seq_no bigint NOT NULL,
            reply_to bigint,
            client_request_id varchar(128),
            content text NOT NULL DEFAULT '',
            topic_id bigint,
            standard_question_id bigint,
            status text NOT NULL,
            outcome text,
            faq_id bigint,
            trace jsonb NOT NULL DEFAULT '{}'::jsonb,
            error_code varchar(80),
            latency_ms integer,
            first_token_ms integer,
            finished_at timestamptz,
            clarifies_message_id bigint,
            as_of date,
            frame jsonb,
            frame_effective jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_chat_messages_session_id FOREIGN KEY (session_id)
                REFERENCES public.chat_sessions(id) ON DELETE CASCADE,
            CONSTRAINT fk_chat_messages_topic_id FOREIGN KEY (topic_id)
                REFERENCES public.topics(id) ON DELETE RESTRICT,
            CONSTRAINT fk_chat_messages_clarifies_message FOREIGN KEY (clarifies_message_id)
                REFERENCES public.chat_messages(id) ON DELETE SET NULL,
            CONSTRAINT uq_chat_messages_session_seq UNIQUE (session_id, seq_no),
            CONSTRAINT uq_chat_messages_session_id UNIQUE (session_id, id),
            CONSTRAINT uq_chat_messages_reply_to UNIQUE (reply_to),
            CONSTRAINT fk_chat_messages_reply_to_same_session FOREIGN KEY (session_id, reply_to)
                REFERENCES public.chat_messages (session_id, id)
                ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
            CONSTRAINT ck_chat_messages_role CHECK (role IN ('user', 'assistant')),
            CONSTRAINT ck_chat_messages_seq_no CHECK (seq_no > 0),
            CONSTRAINT ck_chat_messages_status CHECK (
                status IN ('streaming', 'done', 'error', 'cancelled')
            ),
            CONSTRAINT ck_chat_messages_outcome_values CHECK (
                outcome IS NULL
                OR outcome IN ('answered', 'partial', 'clarify', 'refused', 'unsupported')
            ),
            CONSTRAINT ck_chat_messages_reply_to_role CHECK (
                (role = 'user' AND reply_to IS NULL)
                OR (role = 'assistant' AND reply_to IS NOT NULL)
            ),
            CONSTRAINT ck_chat_messages_client_request_role CHECK (
                (role = 'user' AND client_request_id IS NOT NULL
                    AND client_request_id <> ''
                    AND client_request_id = btrim(client_request_id))
                OR (role = 'assistant' AND client_request_id IS NULL)
            ),
            CONSTRAINT ck_chat_messages_user_status CHECK (role <> 'user' OR status = 'done'),
            CONSTRAINT ck_chat_messages_outcome_status CHECK (
                (outcome IS NOT NULL) = (role = 'assistant' AND status = 'done')
            ),
            CONSTRAINT ck_chat_messages_error_code CHECK (
                (status = 'error' AND error_code IS NOT NULL
                    AND error_code ~ '^[A-Z][A-Z0-9_]*$')
                OR (status <> 'error' AND error_code IS NULL)
            ),
            CONSTRAINT ck_chat_messages_content CHECK (
                content ~ '[^[:space:]]' OR status IN ('streaming', 'error', 'cancelled')
            ),
            CONSTRAINT ck_chat_messages_json_shapes CHECK (
                jsonb_typeof(trace) = 'object'
                AND (frame IS NULL OR jsonb_typeof(frame) = 'object')
                AND (frame_effective IS NULL OR jsonb_typeof(frame_effective) = 'object')
            ),
            CONSTRAINT ck_chat_messages_frame_roles CHECK (
                (role = 'user' OR frame IS NULL)
                AND (role = 'assistant' OR frame_effective IS NULL)
            ),
            CONSTRAINT ck_chat_messages_standard_question_role CHECK (
                role = 'user' OR standard_question_id IS NULL
            ),
            CONSTRAINT ck_chat_messages_faq_role CHECK (
                role = 'assistant' OR faq_id IS NULL
            ),
            CONSTRAINT ck_chat_messages_as_of_role CHECK (
                role = 'user' OR as_of IS NULL
            ),
            CONSTRAINT ck_chat_messages_as_of_not_future CHECK (
                as_of IS NULL OR as_of <= (now() AT TIME ZONE 'Asia/Shanghai')::date
            ),
            CONSTRAINT ck_chat_messages_latency CHECK (
                (latency_ms IS NULL OR latency_ms >= 0)
                AND (first_token_ms IS NULL OR first_token_ms >= 0)
                AND (latency_ms IS NULL OR first_token_ms IS NULL
                    OR first_token_ms <= latency_ms)
            ),
            CONSTRAINT ck_chat_messages_finished_at CHECK (
                (role = 'assistant' AND status = 'streaming' AND finished_at IS NULL)
                OR (role = 'assistant' AND status <> 'streaming'
                    AND finished_at IS NOT NULL AND finished_at >= created_at)
                OR (role = 'user' AND finished_at IS NULL)
            )
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_chat_messages_user_client_request
            ON public.chat_messages (session_id, client_request_id)
            WHERE role = 'user' AND client_request_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_chat_messages_session_streaming
            ON public.chat_messages (session_id)
            WHERE status = 'streaming'
        """
    )
    op.execute(
        """
        CREATE INDEX ix_chat_messages_stale_streaming
            ON public.chat_messages (updated_at, id)
            WHERE status = 'streaming'
        """
    )
    op.execute(
        """
        CREATE INDEX ix_chat_messages_content_trgm
            ON public.chat_messages USING gin (content gin_trgm_ops)
        """
    )

    op.execute(
        """
        CREATE TABLE public.message_citations (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            message_id bigint NOT NULL,
            chunk_id bigint,
            document_id bigint NOT NULL,
            version_no integer NOT NULL,
            doc_title varchar(255) NOT NULL,
            section_title varchar(255),
            page_no integer,
            page_end integer,
            excerpt text NOT NULL,
            rank smallint NOT NULL,
            score double precision,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_message_citations_message_id FOREIGN KEY (message_id)
                REFERENCES public.chat_messages(id) ON DELETE CASCADE,
            CONSTRAINT uq_message_citations_rank UNIQUE (message_id, rank),
            CONSTRAINT ck_message_citations_document_id CHECK (document_id > 0),
            CONSTRAINT ck_message_citations_version_no CHECK (version_no > 0),
            CONSTRAINT ck_message_citations_doc_title CHECK (
                doc_title <> '' AND doc_title = btrim(doc_title)
            ),
            CONSTRAINT ck_message_citations_section_title CHECK (
                section_title IS NULL OR section_title ~ '[^[:space:]]'
            ),
            CONSTRAINT ck_message_citations_pages CHECK (
                (page_no IS NULL AND page_end IS NULL)
                OR (page_no IS NOT NULL AND page_no >= 1
                    AND (page_end IS NULL OR page_end >= page_no))
            ),
            CONSTRAINT ck_message_citations_excerpt CHECK (excerpt <> ''),
            CONSTRAINT ck_message_citations_rank CHECK (rank > 0),
            CONSTRAINT ck_message_citations_score_finite CHECK (
                score IS NULL OR (
                    score > '-Infinity'::float8 AND score < 'Infinity'::float8
                )
            )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX ix_message_citations_chunk_id
            ON public.message_citations (chunk_id)
            WHERE chunk_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX ix_message_citations_document_version
            ON public.message_citations (document_id, version_no)
        """
    )

    _create_triggers()

    op.execute(
        """
        GRANT SELECT ON public.chat_sessions, public.chat_messages, public.message_citations
        TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT INSERT (user_id, title, is_pinned, is_deleted, deleted_at, revision),
            UPDATE (title, is_pinned, is_deleted, deleted_at, revision)
        ON public.chat_sessions TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT INSERT (
            session_id, role, seq_no, reply_to, client_request_id, content, topic_id,
            standard_question_id, status, outcome, faq_id, trace, error_code,
            latency_ms, first_token_ms, finished_at, clarifies_message_id, as_of,
            frame, frame_effective
        ),
            UPDATE (
                content, topic_id, standard_question_id, status, outcome, faq_id,
                trace, error_code, latency_ms, first_token_ms, finished_at,
                frame, frame_effective
            )
        ON public.chat_messages TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT INSERT (
            message_id, chunk_id, document_id, version_no, doc_title, section_title,
            page_no, page_end, excerpt, rank, score
        ) ON public.message_citations TO campusqa_app
        """
    )


def _create_triggers() -> None:
    op.execute(
        """
        CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.chat_sessions
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')
        """
    )
    op.execute(
        """
        CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.chat_messages
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')
        """
    )
    op.execute(
        """
        CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.message_citations
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps()
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_guard_chat_session_update() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
                RAISE check_violation USING MESSAGE = 'chat session user_id is immutable';
            END IF;
            IF OLD.is_deleted AND NOT NEW.is_deleted THEN
                RAISE check_violation USING MESSAGE = 'chat session soft delete cannot be reversed';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER guard_chat_session_update BEFORE UPDATE ON public.chat_sessions
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_chat_session_update()
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_guard_chat_message_update() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.session_id IS DISTINCT FROM OLD.session_id
               OR NEW.role IS DISTINCT FROM OLD.role
               OR NEW.seq_no IS DISTINCT FROM OLD.seq_no
               OR NEW.reply_to IS DISTINCT FROM OLD.reply_to
               OR NEW.client_request_id IS DISTINCT FROM OLD.client_request_id
               OR NEW.as_of IS DISTINCT FROM OLD.as_of THEN
                RAISE check_violation USING MESSAGE = 'chat message identity columns are immutable';
            END IF;

            IF OLD.status <> 'streaming' THEN
                IF (NEW.clarifies_message_id IS DISTINCT FROM OLD.clarifies_message_id
                        AND NEW.clarifies_message_id IS NOT NULL)
                   OR NEW.content IS DISTINCT FROM OLD.content
                   OR NEW.topic_id IS DISTINCT FROM OLD.topic_id
                   OR NEW.standard_question_id IS DISTINCT FROM OLD.standard_question_id
                   OR NEW.status IS DISTINCT FROM OLD.status
                   OR NEW.outcome IS DISTINCT FROM OLD.outcome
                   OR NEW.faq_id IS DISTINCT FROM OLD.faq_id
                   OR NEW.trace IS DISTINCT FROM OLD.trace
                   OR NEW.error_code IS DISTINCT FROM OLD.error_code
                   OR NEW.latency_ms IS DISTINCT FROM OLD.latency_ms
                   OR NEW.first_token_ms IS DISTINCT FROM OLD.first_token_ms
                   OR NEW.finished_at IS DISTINCT FROM OLD.finished_at
                   OR NEW.frame IS DISTINCT FROM OLD.frame
                   OR NEW.frame_effective IS DISTINCT FROM OLD.frame_effective THEN
                    RAISE check_violation USING MESSAGE = 'terminal chat message is immutable';
                END IF;
                RETURN NEW;
            END IF;

            IF NEW.status = 'streaming' THEN
                IF NEW.content IS DISTINCT FROM OLD.content
                   OR NEW.topic_id IS DISTINCT FROM OLD.topic_id
                   OR NEW.standard_question_id IS DISTINCT FROM OLD.standard_question_id
                   OR NEW.outcome IS DISTINCT FROM OLD.outcome
                   OR NEW.faq_id IS DISTINCT FROM OLD.faq_id
                   OR NEW.error_code IS DISTINCT FROM OLD.error_code
                   OR NEW.finished_at IS DISTINCT FROM OLD.finished_at
                   OR NEW.clarifies_message_id IS DISTINCT FROM OLD.clarifies_message_id
                   OR NEW.frame IS DISTINCT FROM OLD.frame
                   OR NEW.frame_effective IS DISTINCT FROM OLD.frame_effective THEN
                    RAISE check_violation USING MESSAGE =
                        'streaming rows only allow trace/latency changes';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER guard_chat_message_update BEFORE UPDATE ON public.chat_messages
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_chat_message_update()
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_validate_chat_message_links() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            target_row RECORD;
        BEGIN
            IF NEW.reply_to IS NOT NULL THEN
                SELECT role, session_id INTO target_row
                FROM public.chat_messages WHERE id = NEW.reply_to;
                IF NOT FOUND
                   OR target_row.session_id IS DISTINCT FROM NEW.session_id
                   OR target_row.role <> 'user' THEN
                    RAISE check_violation USING MESSAGE =
                        'reply_to must reference a user message in the same session';
                END IF;
            END IF;
            IF NEW.clarifies_message_id IS NOT NULL THEN
                IF NEW.role <> 'user' THEN
                    RAISE check_violation USING MESSAGE =
                        'clarifies_message_id is only allowed on user rows';
                END IF;
                SELECT role, status, outcome, session_id INTO target_row
                FROM public.chat_messages WHERE id = NEW.clarifies_message_id;
                IF NOT FOUND
                   OR target_row.session_id IS DISTINCT FROM NEW.session_id
                   OR target_row.role <> 'assistant'
                   OR target_row.status <> 'done'
                   OR target_row.outcome <> 'clarify' THEN
                    RAISE check_violation USING MESSAGE =
                        'clarifies_message_id target must be a same-session done clarify assistant';
                END IF;
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_chat_messages_validate_links
        AFTER INSERT OR UPDATE ON public.chat_messages
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_validate_chat_message_links()
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_guard_message_citation_update() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.message_id IS DISTINCT FROM OLD.message_id
               OR NEW.document_id IS DISTINCT FROM OLD.document_id
               OR NEW.version_no IS DISTINCT FROM OLD.version_no
               OR NEW.doc_title IS DISTINCT FROM OLD.doc_title
               OR NEW.section_title IS DISTINCT FROM OLD.section_title
               OR NEW.page_no IS DISTINCT FROM OLD.page_no
               OR NEW.page_end IS DISTINCT FROM OLD.page_end
               OR NEW.excerpt IS DISTINCT FROM OLD.excerpt
               OR NEW.rank IS DISTINCT FROM OLD.rank
               OR NEW.score IS DISTINCT FROM OLD.score
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE check_violation USING MESSAGE =
                    'citation snapshot is immutable; only chunk_id may be cleared by FK';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER guard_message_citation_update BEFORE UPDATE ON public.message_citations
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_message_citation_update()
        """
    )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_assert_citation_consistency() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            v_message_id bigint;
            v_role text;
            v_status text;
            v_outcome text;
            v_count bigint;
        BEGIN
            IF TG_ARGV[0] = 'message' THEN
                v_message_id := NEW.id;
            ELSE
                v_message_id := NEW.message_id;
            END IF;

            SELECT role, status, outcome INTO v_role, v_status, v_outcome
            FROM public.chat_messages WHERE id = v_message_id;
            IF NOT FOUND THEN
                RETURN NULL;
            END IF;

            SELECT count(*) INTO v_count
            FROM public.message_citations WHERE message_id = v_message_id;

            IF v_role = 'assistant' AND v_status = 'done'
               AND v_outcome IN ('answered', 'partial') THEN
                IF v_count = 0 THEN
                    RAISE check_violation USING MESSAGE =
                        'done answered/partial message requires at least one citation';
                END IF;
            ELSIF v_count <> 0 THEN
                RAISE check_violation USING MESSAGE =
                    'non-evidence message status/outcome forbids citations';
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_chat_messages_citation_consistency
        AFTER INSERT OR UPDATE ON public.chat_messages
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_assert_citation_consistency('message')
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER trg_message_citations_consistency
        AFTER INSERT OR UPDATE ON public.message_citations
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_assert_citation_consistency('citation')
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.message_citations")
    op.execute("DROP TABLE public.chat_messages")
    op.execute("DROP TABLE public.chat_sessions")
    op.execute("DROP FUNCTION public.campusqa_assert_citation_consistency()")
    op.execute("DROP FUNCTION public.campusqa_guard_message_citation_update()")
    op.execute("DROP FUNCTION public.campusqa_validate_chat_message_links()")
    op.execute("DROP FUNCTION public.campusqa_guard_chat_message_update()")
    op.execute("DROP FUNCTION public.campusqa_guard_chat_session_update()")
