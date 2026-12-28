"""创建 FAQ 审核工作区、发布校验与文档来源变更联动（G4-B / FR-A06）。"""

from alembic import op

revision = "0014_faqs"
down_revision = "0013_embedding_space_switch"
branch_labels = None
depends_on = None


_UPGRADE_STATEMENTS = (
    r"""
    CREATE TABLE public.faqs (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        question varchar(500) NOT NULL,
        answer text NOT NULL,
        topic_id bigint NOT NULL REFERENCES public.topics(id) ON DELETE RESTRICT,
        standard_question_id bigint REFERENCES public.standard_questions(id) ON DELETE SET NULL,
        document_id bigint NOT NULL,
        version_no integer NOT NULL,
        chunk_ids bigint[] NOT NULL,
        normalized_key text NOT NULL,
        embedding public.vector(1024),
        enabled boolean NOT NULL DEFAULT false,
        created_by bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        reviewed_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
        hit_count bigint NOT NULL DEFAULT 0,
        status varchar(20) NOT NULL DEFAULT 'draft',
        reviewed_at timestamptz,
        revision integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        deleted_at timestamptz,
        CONSTRAINT fk_faqs_document_version
            FOREIGN KEY (document_id, version_no)
            REFERENCES public.document_versions(document_id, version_no) ON DELETE RESTRICT,
        CONSTRAINT ck_faqs_question CHECK (
            btrim(question) <> '' AND char_length(question) <= 500
        ),
        CONSTRAINT ck_faqs_answer CHECK (
            btrim(answer) <> '' AND char_length(answer) <= 10000
        ),
        CONSTRAINT ck_faqs_normalized_key CHECK (btrim(normalized_key) <> ''),
        CONSTRAINT ck_faqs_status CHECK (status IN ('draft', 'published', 'review', 'disabled')),
        CONSTRAINT ck_faqs_enabled_status CHECK (enabled = (status = 'published')),
        CONSTRAINT ck_faqs_chunk_ids CHECK (
            cardinality(chunk_ids) BETWEEN 1 AND 50
            AND array_position(chunk_ids, NULL) IS NULL
        ),
        CONSTRAINT ck_faqs_hit_count CHECK (hit_count >= 0),
        CONSTRAINT ck_faqs_revision CHECK (revision > 0),
        CONSTRAINT ck_faqs_published_review CHECK (
            status <> 'published' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)
        ),
        CONSTRAINT ck_faqs_deleted_at CHECK (
            deleted_at IS NULL
            OR (deleted_at >= created_at AND status = 'disabled' AND enabled = false)
        )
    )
    """,
    r"""
    CREATE INDEX ix_faqs_status_updated
    ON public.faqs (status, updated_at DESC, id DESC)
    """,
    r"""
    CREATE INDEX ix_faqs_topic_status
    ON public.faqs (topic_id, status, updated_at DESC)
    """,
    r"""
    CREATE INDEX ix_faqs_document_version
    ON public.faqs (document_id, version_no)
    WHERE deleted_at IS NULL
    """,
    r"""
    CREATE UNIQUE INDEX uq_faqs_published_source_key
    ON public.faqs (normalized_key, document_id, version_no)
    WHERE status = 'published' AND deleted_at IS NULL
    """,
    r"""
    CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.faqs
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')
    """,
    r"""
    CREATE FUNCTION public.campusqa_validate_faq_publish() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    DECLARE
        chunk_count integer;
        marker_count integer;
        marker_distinct integer;
        marker_min integer;
        marker_max integer;
    BEGIN
        IF NEW.status <> 'published' THEN
            IF NEW.enabled THEN
                RAISE check_violation USING MESSAGE = 'faq enabled requires published status';
            END IF;
            RETURN NEW;
        END IF;
        IF NEW.reviewed_by IS NULL OR NEW.reviewed_at IS NULL THEN
            RAISE check_violation USING MESSAGE = 'published faq requires review';
        END IF;
        IF NOT EXISTS (
            SELECT 1 FROM public.users AS u
            WHERE u.id = NEW.reviewed_by AND u.role = 'admin'
        ) THEN
            RAISE check_violation USING MESSAGE = 'faq reviewer must be admin';
        END IF;
        chunk_count := cardinality(NEW.chunk_ids);
        IF chunk_count IS NULL OR chunk_count < 1 THEN
            RAISE check_violation USING MESSAGE = 'published faq requires chunk ids';
        END IF;
        IF (
            SELECT count(DISTINCT cid) FROM unnest(NEW.chunk_ids) AS cid
        ) <> chunk_count THEN
            RAISE check_violation USING MESSAGE = 'published faq chunk ids must be unique';
        END IF;
        IF NOT EXISTS (
            SELECT 1
            FROM public.documents AS d
            JOIN public.document_versions AS v
              ON v.document_id = d.id AND v.version_no = d.current_version
            WHERE d.id = NEW.document_id
              AND d.publish_status = 'published'
              AND d.current_version = NEW.version_no
              AND v.status = 'ready'
              AND (
                v.valid_from IS NULL
                OR v.valid_from <= (now() AT TIME ZONE 'Asia/Shanghai')::date
              )
              AND (
                v.valid_to IS NULL
                OR v.valid_to >= (now() AT TIME ZONE 'Asia/Shanghai')::date
              )
        ) THEN
            RAISE check_violation USING MESSAGE = 'faq source is not current published version';
        END IF;
        IF EXISTS (
            SELECT 1
            FROM unnest(NEW.chunk_ids) AS cid
            WHERE NOT EXISTS (
                SELECT 1 FROM public.chunks AS c
                WHERE c.id = cid
                  AND c.document_id = NEW.document_id
                  AND c.version_no = NEW.version_no
                  AND NOT c.is_deleted
            )
        ) THEN
            RAISE check_violation USING MESSAGE = 'faq chunk ids do not belong to source';
        END IF;
        SELECT
            count(*),
            count(DISTINCT (citation[1])::integer),
            min((citation[1])::integer),
            max((citation[1])::integer)
        INTO marker_count, marker_distinct, marker_min, marker_max
        FROM regexp_matches(NEW.answer, '\[([0-9]+)\]', 'g') AS matches(citation);
        IF marker_count IS NULL
           OR marker_distinct <> chunk_count
           OR marker_min <> 1
           OR marker_max <> chunk_count THEN
            RAISE check_violation USING MESSAGE = 'faq answer citations mismatch chunk ids';
        END IF;
        RETURN NEW;
    END;
    $$
    """,
    r"""
    CREATE TRIGGER validate_faq_publish BEFORE INSERT OR UPDATE ON public.faqs
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_validate_faq_publish()
    """,
    r"""
    CREATE FUNCTION public.campusqa_review_faqs_on_document_change() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
    BEGIN
        IF NEW.publish_status IN ('disabled', 'deleted')
           OR (
               NEW.publish_status = 'published'
               AND NEW.current_version IS DISTINCT FROM OLD.current_version
           ) THEN
            WITH changed AS (
                UPDATE public.faqs
                SET status = 'review',
                    enabled = false,
                    reviewed_by = NULL,
                    reviewed_at = NULL,
                    revision = revision + 1,
                    updated_at = now()
                WHERE document_id = NEW.id
                  AND status = 'published'
                  AND (
                      NEW.publish_status <> 'published'
                      OR version_no IS DISTINCT FROM NEW.current_version
                  )
                RETURNING id
            )
            INSERT INTO public.audit_logs (actor_id, action, target_type, target_id, detail)
            SELECT
                NULL,
                'faq.review',
                'faq',
                id,
                jsonb_build_object(
                    'reason',
                    CASE
                        WHEN NEW.publish_status = 'published' THEN 'source_version_changed'
                        ELSE 'source_' || NEW.publish_status
                    END,
                    'documentId', NEW.id,
                    'previousVersionNo', OLD.current_version
                )
            FROM changed;
        END IF;
        RETURN NEW;
    END;
    $$
    """,
    r"""
    CREATE TRIGGER review_faqs_on_document_change
    AFTER UPDATE OF publish_status, current_version ON public.documents
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_review_faqs_on_document_change()
    """,
    r"""
    ALTER TABLE public.chat_messages
        ADD CONSTRAINT fk_chat_messages_faq_id
        FOREIGN KEY (faq_id) REFERENCES public.faqs(id) ON DELETE RESTRICT
    """,
    r"""
    GRANT SELECT ON public.faqs TO campusqa_app
    """,
    r"""
    GRANT INSERT (
        question, answer, topic_id, standard_question_id,
        document_id, version_no, chunk_ids, normalized_key, embedding,
        enabled, created_by, reviewed_by, hit_count, status, reviewed_at
    ) ON public.faqs TO campusqa_app
    """,
    r"""
    GRANT UPDATE (
        question, answer, topic_id, standard_question_id,
        document_id, version_no, chunk_ids, normalized_key, embedding,
        enabled, reviewed_by, status, reviewed_at, revision, deleted_at, updated_at
    ) ON public.faqs TO campusqa_app
    """,
    r"""
    GRANT USAGE, SELECT ON SEQUENCE public.faqs_id_seq TO campusqa_app
    """,
)


_DOWNGRADE_STATEMENTS = (
    r"""
    ALTER TABLE public.chat_messages
        DROP CONSTRAINT IF EXISTS fk_chat_messages_faq_id
    """,
    r"""
    DROP TRIGGER IF EXISTS review_faqs_on_document_change ON public.documents
    """,
    r"""
    DROP TRIGGER IF EXISTS validate_faq_publish ON public.faqs
    """,
    r"""
    DROP TRIGGER IF EXISTS maintain_timestamps ON public.faqs
    """,
    r"DROP TABLE IF EXISTS public.faqs",
    r"DROP FUNCTION IF EXISTS public.campusqa_review_faqs_on_document_change()",
    r"DROP FUNCTION IF EXISTS public.campusqa_validate_faq_publish()",
)


def upgrade() -> None:
    for statement in _UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in _DOWNGRADE_STATEMENTS:
        op.execute(statement)
