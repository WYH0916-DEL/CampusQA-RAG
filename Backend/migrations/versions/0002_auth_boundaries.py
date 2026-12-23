"""Persist the rolling login window and make session revocation chronological."""

from alembic import op

revision = "0002_auth_boundaries"
down_revision = "0001_platform"
branch_labels = None
depends_on = None


def _set_timestamp_functions(update_time: str, revocation_time: str) -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.campusqa_maintain_timestamps() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE check_violation USING MESSAGE = 'created_at is immutable';
            END IF;
            IF TG_ARGV[0] = 'updated_at' THEN
                NEW.updated_at := {update_time};
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.campusqa_revoke_changed_user_sessions() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            UPDATE public.login_sessions
            SET revoked_at = {revocation_time}
            WHERE user_id = NEW.id AND revoked_at IS NULL;
            RETURN NULL;
        END;
        $$
        """
    )


def upgrade() -> None:
    for table in ("users", "login_attempt_buckets"):
        op.execute(
            f"""
            ALTER TABLE public.{table}
                ADD COLUMN recent_failed_at timestamptz[] NOT NULL DEFAULT '{{}}',
                ADD CONSTRAINT ck_{table}_recent_failed_at CHECK (
                    cardinality(recent_failed_at) BETWEEN 0 AND 5
                    AND array_position(recent_failed_at, NULL) IS NULL
                )
            """
        )

    # The old aggregate retains only the start of its window.
    op.execute("ALTER TABLE public.users DISABLE TRIGGER maintain_timestamps")
    for table in ("users", "login_attempt_buckets"):
        op.execute(
            f"""
            UPDATE public.{table}
            SET recent_failed_at = array_fill(fail_since, ARRAY[least(failed_count, 5)])
            WHERE failed_count > 0 AND fail_since IS NOT NULL
            """
        )
    op.execute("ALTER TABLE public.users ENABLE TRIGGER maintain_timestamps")

    op.execute("ALTER TABLE public.login_sessions DISABLE TRIGGER keep_session_revocation")
    op.execute(
        "UPDATE public.login_sessions SET revoked_at = created_at WHERE revoked_at < created_at"
    )
    op.execute("ALTER TABLE public.login_sessions ENABLE TRIGGER keep_session_revocation")
    op.execute(
        """
        ALTER TABLE public.login_sessions
            ADD COLUMN login_request_digest bytea,
            ADD CONSTRAINT ck_login_sessions_login_request_digest CHECK (
                octet_length(login_request_digest) = 32
            ),
            ADD CONSTRAINT uq_login_sessions_user_request_digest UNIQUE (
                user_id, login_request_digest
            ),
            ADD CONSTRAINT ck_login_sessions_revocation_time CHECK (revoked_at >= created_at)
        """
    )

    _set_timestamp_functions(
        "GREATEST(OLD.updated_at, pg_catalog.clock_timestamp())",
        "GREATEST(created_at, pg_catalog.clock_timestamp())",
    )
    op.execute("GRANT UPDATE (recent_failed_at) ON public.users TO campusqa_app")
    op.execute(
        "GRANT INSERT (recent_failed_at), UPDATE (recent_failed_at) "
        "ON public.login_attempt_buckets TO campusqa_app"
    )
    op.execute("GRANT INSERT (login_request_digest) ON public.login_sessions TO campusqa_app")


def downgrade() -> None:
    _set_timestamp_functions("pg_catalog.statement_timestamp()", "pg_catalog.statement_timestamp()")
    op.execute(
        """
        ALTER TABLE public.login_sessions
            DROP CONSTRAINT ck_login_sessions_revocation_time,
            DROP COLUMN login_request_digest
        """
    )
    op.execute("ALTER TABLE public.login_attempt_buckets DROP COLUMN recent_failed_at")
    op.execute("ALTER TABLE public.users DROP COLUMN recent_failed_at")
