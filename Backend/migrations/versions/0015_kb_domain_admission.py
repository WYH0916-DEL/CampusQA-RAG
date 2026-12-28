"""开放知识库部门字典并新增文档/引用 doc_kind 与 issuer 列（D-28 / PR-D2）。"""

from alembic import op

revision = "0015_kb_domain_admission"
down_revision = "0014_faqs"
branch_labels = None
depends_on = None


_UPGRADE_STATEMENTS = (
    r"""
    ALTER TABLE public.document_versions
        ADD COLUMN issuer varchar(200),
        ADD COLUMN doc_kind text NOT NULL DEFAULT 'policy',
        ADD CONSTRAINT ck_document_versions_doc_kind
            CHECK (doc_kind IN ('policy', 'guide', 'reference', 'form')),
        ADD CONSTRAINT ck_document_versions_issuer
            CHECK (issuer IS NULL OR (btrim(issuer) <> '' AND char_length(issuer) <= 200))
    """,
    r"""
    ALTER TABLE public.documents
        ADD COLUMN issuer varchar(200),
        ADD COLUMN doc_kind text NOT NULL DEFAULT 'policy',
        ADD CONSTRAINT ck_documents_doc_kind
            CHECK (doc_kind IN ('policy', 'guide', 'reference', 'form')),
        ADD CONSTRAINT ck_documents_issuer
            CHECK (issuer IS NULL OR (btrim(issuer) <> '' AND char_length(issuer) <= 200))
    """,
    r"""
    ALTER TABLE public.message_citations
        ADD COLUMN doc_kind varchar(16),
        ADD COLUMN issuer varchar(200),
        ADD CONSTRAINT ck_message_citations_doc_kind
            CHECK (doc_kind IS NULL OR doc_kind IN ('policy', 'guide', 'reference')),
        ADD CONSTRAINT ck_message_citations_issuer
            CHECK (issuer IS NULL OR (btrim(issuer) <> '' AND char_length(issuer) <= 200))
    """,
    r"""
    CREATE INDEX ix_documents_published_doc_kind
        ON public.documents (publish_status, doc_kind, id)
    """,
    r"""
    GRANT INSERT (doc_kind, issuer) ON public.message_citations TO campusqa_app
    """,
    r"""
    INSERT INTO public.departments (name, sort_order, enabled)
    VALUES
        ('研究生院', 5, true),
        ('国际交流处', 6, true),
        ('财务处', 7, true),
        ('学校办公室', 8, true)
    ON CONFLICT (name) DO NOTHING
    """,
)


_DOWNGRADE_STATEMENTS = (
    r"""
    DROP INDEX IF EXISTS public.ix_documents_published_doc_kind
    """,
    r"""
    ALTER TABLE public.message_citations
        DROP CONSTRAINT IF EXISTS ck_message_citations_issuer,
        DROP CONSTRAINT IF EXISTS ck_message_citations_doc_kind
    """,
    r"""
    ALTER TABLE public.message_citations
        DROP COLUMN IF EXISTS issuer,
        DROP COLUMN IF EXISTS doc_kind
    """,
    r"""
    ALTER TABLE public.documents
        DROP CONSTRAINT IF EXISTS ck_documents_issuer,
        DROP CONSTRAINT IF EXISTS ck_documents_doc_kind
    """,
    r"""
    ALTER TABLE public.documents
        DROP COLUMN IF EXISTS issuer,
        DROP COLUMN IF EXISTS doc_kind
    """,
    r"""
    ALTER TABLE public.document_versions
        DROP CONSTRAINT IF EXISTS ck_document_versions_issuer,
        DROP CONSTRAINT IF EXISTS ck_document_versions_doc_kind
    """,
    r"""
    ALTER TABLE public.document_versions
        DROP COLUMN IF EXISTS issuer,
        DROP COLUMN IF EXISTS doc_kind
    """,
)


def upgrade() -> None:
    for statement in _UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in _DOWNGRADE_STATEMENTS:
        op.execute(statement)
