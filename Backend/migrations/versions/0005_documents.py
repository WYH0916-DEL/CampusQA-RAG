"""创建文档、修订与知识块表，支撑 G2-C 入库、编辑、发布和 G2-D 只读查询。"""

from alembic import op

revision = "0005_documents"
down_revision = "0004_chat_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.documents (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            title varchar(255) NOT NULL,
            dept_id bigint NOT NULL REFERENCES public.departments(id) ON DELETE RESTRICT,
            topic_id bigint NOT NULL REFERENCES public.topics(id) ON DELETE RESTRICT,
            uploaded_by bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            current_version integer,
            candidate_version integer,
            status text NOT NULL DEFAULT 'pending',
            publish_status text NOT NULL DEFAULT 'draft',
            error_msg text,
            is_deleted boolean GENERATED ALWAYS AS (publish_status = 'deleted') STORED,
            deleted_at timestamptz,
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_documents_title CHECK (btrim(title) <> ''),
            CONSTRAINT ck_documents_status CHECK (status IN ('pending','processing','ready','failed')),
            CONSTRAINT ck_documents_publish_status CHECK (
                publish_status IN ('draft','published','disabled','deleted')
            ),
            CONSTRAINT ck_documents_version_positive CHECK (current_version IS NULL OR current_version > 0),
            CONSTRAINT ck_documents_candidate_version_positive CHECK (
                candidate_version IS NULL OR candidate_version > 0
            ),
            CONSTRAINT ck_documents_revision_positive CHECK (revision > 0),
            CONSTRAINT ck_documents_deleted_at CHECK (
                (publish_status = 'deleted' AND deleted_at IS NOT NULL)
                OR (publish_status <> 'deleted' AND deleted_at IS NULL)
            )
        )
        """
    )
    op.execute(
        """
        CREATE TABLE public.document_versions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            document_id bigint NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
            version_no integer NOT NULL,
            change_type text NOT NULL DEFAULT 'upload',
            summary text,
            created_by bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            title varchar(255) NOT NULL,
            dept_id bigint NOT NULL REFERENCES public.departments(id) ON DELETE RESTRICT,
            topic_id bigint NOT NULL REFERENCES public.topics(id) ON DELETE RESTRICT,
            file_name varchar(255) NOT NULL,
            file_type varchar(10) NOT NULL,
            file_size bigint NOT NULL,
            file_hash char(64) NOT NULL,
            storage_path text NOT NULL,
            preview_path text,
            policy_no varchar(100),
            source_url text,
            issued_on date,
            valid_from date,
            valid_to date,
            audiences text[] NOT NULL DEFAULT '{}',
            grades smallint[] NOT NULL DEFAULT '{}',
            campuses text[] NOT NULL DEFAULT '{}',
            supersedes_id bigint REFERENCES public.documents(id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'pending',
            stage text NOT NULL DEFAULT 'queued',
            progress integer NOT NULL DEFAULT 0,
            task_key text,
            run_id uuid,
            lease_until timestamptz,
            attempts integer NOT NULL DEFAULT 0,
            chunk_count integer NOT NULL DEFAULT 0,
            embedding_model text,
            extracted_text text,
            error_code varchar(64),
            error_msg text,
            published_at timestamptz,
            revision integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_document_versions_document_version UNIQUE (document_id, version_no),
            CONSTRAINT uq_document_versions_created_task UNIQUE (created_by, task_key),
            CONSTRAINT ck_document_versions_version_positive CHECK (version_no > 0),
            CONSTRAINT ck_document_versions_change_type CHECK (
                change_type IN ('upload','reprocess','chunk_edit','rollback')
            ),
            CONSTRAINT ck_document_versions_file_type CHECK (file_type IN ('pdf','docx','pptx')),
            CONSTRAINT ck_document_versions_file_size CHECK (file_size BETWEEN 1 AND 52428800),
            CONSTRAINT ck_document_versions_hash CHECK (file_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_document_versions_dates CHECK (
                valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to
            ),
            CONSTRAINT ck_document_versions_arrays CHECK (
                array_position(audiences, NULL) IS NULL
                AND array_position(grades, NULL) IS NULL
                AND array_position(campuses, NULL) IS NULL
            ),
            CONSTRAINT ck_document_versions_supersedes_not_self CHECK (
                supersedes_id IS NULL OR supersedes_id <> document_id
            ),
            CONSTRAINT ck_document_versions_status CHECK (
                status IN ('pending','processing','ready','failed')
            ),
            CONSTRAINT ck_document_versions_progress CHECK (progress BETWEEN 0 AND 100),
            CONSTRAINT ck_document_versions_counts CHECK (attempts >= 0 AND chunk_count >= 0),
            CONSTRAINT ck_document_versions_ready CHECK (status <> 'ready' OR chunk_count > 0),
            CONSTRAINT ck_document_versions_revision CHECK (revision > 0)
        )
        """
    )
    op.execute(
        """
        ALTER TABLE public.documents
            ADD CONSTRAINT fk_documents_current_version
            FOREIGN KEY (id, current_version)
            REFERENCES public.document_versions(document_id, version_no)
            ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
        """
    )
    op.execute(
        """
        ALTER TABLE public.documents
            ADD CONSTRAINT fk_documents_candidate_version
            FOREIGN KEY (id, candidate_version)
            REFERENCES public.document_versions(document_id, version_no)
            ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED
        """
    )
    op.execute(
        """
        CREATE TABLE public.chunks (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            document_id bigint NOT NULL,
            version_no integer NOT NULL,
            chunk_index integer NOT NULL,
            section_title text,
            page_no integer,
            page_end integer,
            char_start integer NOT NULL,
            char_end integer NOT NULL,
            source_text text NOT NULL,
            content text NOT NULL,
            search_text text NOT NULL,
            token_count integer NOT NULL,
            revision integer NOT NULL DEFAULT 1,
            is_deleted boolean NOT NULL DEFAULT false,
            embedding public.vector(1024),
            embedding_model varchar(100),
            search_vector tsvector GENERATED ALWAYS AS (
                to_tsvector('simple'::regconfig, coalesce(search_text, ''))
            ) STORED,
            source_locator jsonb NOT NULL DEFAULT '[]'::jsonb,
            edit_reason varchar(500),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT fk_chunks_version FOREIGN KEY (document_id, version_no)
                REFERENCES public.document_versions(document_id, version_no) ON DELETE CASCADE,
            CONSTRAINT ck_chunks_index_positive CHECK (chunk_index > 0),
            CONSTRAINT ck_chunks_page_range CHECK (
                (page_no IS NULL AND page_end IS NULL)
                OR (page_no > 0 AND page_end >= page_no)
            ),
            CONSTRAINT ck_chunks_char_range CHECK (char_start >= 0 AND char_end > char_start),
            CONSTRAINT ck_chunks_content_nonempty CHECK (btrim(content) <> ''),
            CONSTRAINT ck_chunks_search_text_nonempty CHECK (btrim(search_text) <> ''),
            CONSTRAINT ck_chunks_token_count_positive CHECK (token_count > 0),
            CONSTRAINT ck_chunks_source_locator_array CHECK (jsonb_typeof(source_locator) = 'array'),
            CONSTRAINT ck_chunks_revision_positive CHECK (revision > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_chunks_active_index ON public.chunks "
        "(document_id, version_no, chunk_index) WHERE NOT is_deleted"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM public.message_citations AS mc
                WHERE mc.chunk_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM public.chunks AS c WHERE c.id = mc.chunk_id)
            ) THEN
                RAISE EXCEPTION 'message_citations 含无法关联 chunks 的孤儿 chunk_id，拒绝建外键';
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        ALTER TABLE public.message_citations
            ADD CONSTRAINT fk_message_citations_chunk_id
            FOREIGN KEY (chunk_id) REFERENCES public.chunks(id) ON DELETE SET NULL
        """
    )
    op.execute(
        "CREATE INDEX ix_chunks_document_version ON public.chunks (document_id, version_no, chunk_index)"
    )
    op.execute(
        "CREATE INDEX ix_chunks_search_vector ON public.chunks USING gin (search_vector)"
    )
    op.execute(
        "CREATE INDEX ix_chunks_embedding_hnsw ON public.chunks "
        "USING hnsw (embedding public.vector_cosine_ops) WITH (m = 16, ef_construction = 64) "
        "WHERE NOT is_deleted AND embedding IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_documents_publish_department "
        "ON public.documents (publish_status, dept_id, topic_id, id)"
    )
    op.execute(
        "CREATE INDEX ix_documents_task_queue ON public.documents (status, updated_at)"
    )
    op.execute(
        "CREATE INDEX ix_documents_deleted ON public.documents (deleted_at) "
        "WHERE deleted_at IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_document_versions_task_queue "
        "ON public.document_versions (status, lease_until, id)"
    )
    op.execute(
        "CREATE INDEX ix_document_versions_file_hash "
        "ON public.document_versions (file_hash, file_size)"
    )
    op.execute(
        """
        CREATE FUNCTION public.campusqa_touch_document_timestamp() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := pg_catalog.statement_timestamp();
            RETURN NEW;
        END;
        $$
        """
    )
    for table in ("documents", "document_versions", "chunks"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_updated_at BEFORE UPDATE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.campusqa_touch_document_timestamp()"
        )
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE ON public.documents, public.document_versions, public.chunks
        TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT USAGE ON SEQUENCE public.documents_id_seq, public.document_versions_id_seq,
            public.chunks_id_seq TO campusqa_app
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE public.message_citations "
        "DROP CONSTRAINT IF EXISTS fk_message_citations_chunk_id"
    )
    op.execute("DROP TABLE public.chunks")
    op.execute(
        "ALTER TABLE public.documents DROP CONSTRAINT IF EXISTS fk_documents_current_version"
    )
    op.execute(
        "ALTER TABLE public.documents DROP CONSTRAINT IF EXISTS fk_documents_candidate_version"
    )
    op.execute("DROP TABLE public.document_versions")
    op.execute("DROP TABLE public.documents")
    op.execute("DROP FUNCTION public.campusqa_touch_document_timestamp()")
