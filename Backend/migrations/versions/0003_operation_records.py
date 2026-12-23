"""Add append-only audit records and scoped operation keys."""

from alembic import op

revision = "0003_operation_records"
down_revision = "0002_auth_boundaries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE public.audit_logs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            actor_id bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            action varchar(80) NOT NULL,
            target_type varchar(80) NOT NULL,
            target_id bigint,
            detail jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_audit_logs_action CHECK (action ~ '^[a-z][a-z0-9_.]*$'),
            CONSTRAINT ck_audit_logs_target_type CHECK (target_type ~ '^[a-z][a-z0-9_]*$'),
            CONSTRAINT ck_audit_logs_target_id CHECK (target_id > 0),
            CONSTRAINT ck_audit_logs_detail CHECK (jsonb_typeof(detail) = 'object')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_audit_logs_actor_time ON public.audit_logs (actor_id, created_at DESC)"
    )
    op.execute(
        "CREATE INDEX ix_audit_logs_target_time "
        "ON public.audit_logs (target_type, target_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.audit_logs
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps()
        """
    )

    op.execute(
        """
        CREATE TABLE public.operation_keys (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            actor_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            method text NOT NULL,
            path text NOT NULL,
            request_key varchar(128) NOT NULL,
            request_hash char(64) NOT NULL,
            status text NOT NULL DEFAULT 'processing',
            result_ref text,
            expires_at timestamptz NOT NULL DEFAULT (now() + interval '24 hours'),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_operation_keys_scope UNIQUE (actor_id, method, path, request_key),
            CONSTRAINT ck_operation_keys_method CHECK (method ~ '^[A-Z]+$'),
            CONSTRAINT ck_operation_keys_path CHECK (
                path ~ '^(/[a-zA-Z0-9_-]+)+$' AND octet_length(path) <= 2048
            ),
            CONSTRAINT ck_operation_keys_request_key CHECK (
                request_key <> '' AND request_key !~ '[[:space:]]'
            ),
            CONSTRAINT ck_operation_keys_request_hash CHECK (request_hash ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_operation_keys_status CHECK (status IN ('processing', 'done', 'failed')),
            CONSTRAINT ck_operation_keys_result_ref CHECK (result_ref ~ '^[1-9][0-9]{0,18}$'),
            CONSTRAINT ck_operation_keys_expiry CHECK (expires_at > created_at)
        )
        """
    )
    op.execute("CREATE INDEX ix_operation_keys_expiry ON public.operation_keys (expires_at)")
    op.execute(
        """
        CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.operation_keys
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')
        """
    )
    op.execute(
        """
        GRANT SELECT, INSERT (actor_id, action, target_type, target_id, detail)
        ON public.audit_logs TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT SELECT,
            INSERT (
                actor_id, method, path, request_key, request_hash, status, result_ref, expires_at
            ),
            UPDATE (request_hash, status, result_ref, expires_at)
        ON public.operation_keys TO campusqa_app
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE public.operation_keys")
    op.execute("DROP TABLE public.audit_logs")
