"""创建 G1 认证与分类基础表。"""

from alembic import op

revision = "0001_platform"
down_revision = "20261223_a08_routes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF current_setting('server_version_num')::integer / 10000 <> 16 THEN
                RAISE EXCEPTION 'CampusQA 要求 PostgreSQL 16';
            END IF;
            IF (
                SELECT count(*) FROM pg_catalog.pg_extension
                WHERE extname IN ('vector', 'pg_trgm')
                    AND extnamespace = 'public'::regnamespace
            ) <> 2 THEN
                RAISE EXCEPTION '迁移前请先在 public 模式安装 vector 与 pg_trgm 扩展';
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'campusqa_app') THEN
                RAISE EXCEPTION '迁移前请先创建 campusqa_app 运行角色';
            END IF;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TABLE public.users (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            username varchar(64) NOT NULL,
            password_hash text NOT NULL,
            role text NOT NULL DEFAULT 'user',
            identity_type text NOT NULL DEFAULT 'unset',
            nickname varchar(40) NOT NULL DEFAULT '校园用户',
            avatar_url varchar(512),
            notify_enabled boolean NOT NULL DEFAULT true,
            enabled boolean NOT NULL DEFAULT true,
            failed_count integer NOT NULL DEFAULT 0,
            fail_since timestamptz,
            locked_until timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_users_username CHECK (
                username <> '' AND username !~ '^[[:space:]]|[[:space:]]$'
            ),
            CONSTRAINT ck_users_password_hash CHECK (password_hash ~ '[^[:space:]]'),
            CONSTRAINT ck_users_role CHECK (role IN ('user', 'admin')),
            CONSTRAINT ck_users_identity_type CHECK (
                identity_type IN ('undergraduate', 'graduate', 'staff', 'unset')
            ),
            CONSTRAINT ck_users_nickname CHECK (nickname ~ '[^[:space:]]'),
            CONSTRAINT ck_users_failed_count CHECK (failed_count >= 0)
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_users_username_lower ON public.users (lower(username))")
    op.execute(
        """
        CREATE TABLE public.login_sessions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id bigint NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
            jti uuid NOT NULL UNIQUE,
            expires_at timestamptz NOT NULL,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_login_sessions_expiry CHECK (expires_at > created_at)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_login_sessions_user_expiry ON public.login_sessions (user_id, expires_at)"
    )
    op.execute("CREATE INDEX ix_login_sessions_expiry ON public.login_sessions (expires_at)")

    op.execute(
        """
        CREATE TABLE public.login_attempt_buckets (
            slot integer GENERATED ALWAYS AS IDENTITY (MINVALUE 1 MAXVALUE 65536 CYCLE) PRIMARY KEY,
            name_digest bytea NOT NULL UNIQUE,
            failed_count integer NOT NULL,
            fail_since timestamptz NOT NULL,
            locked_until timestamptz,
            CONSTRAINT ck_login_attempt_buckets_slot CHECK (slot BETWEEN 1 AND 65536),
            CONSTRAINT ck_login_attempt_buckets_name_digest CHECK (octet_length(name_digest) = 32),
            CONSTRAINT ck_login_attempt_buckets_failed_count CHECK (failed_count >= 0)
        )
        """
    )

    for table in ("departments", "topics"):
        op.execute(
            f"""
            CREATE TABLE public.{table} (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                name varchar(80) NOT NULL UNIQUE,
                sort_order integer NOT NULL DEFAULT 0,
                enabled boolean NOT NULL DEFAULT true,
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_{table}_name CHECK (name ~ '[^[:space:]]'),
                CONSTRAINT ck_{table}_sort_order CHECK (sort_order >= 0)
            )
            """
        )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_maintain_timestamps() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE check_violation USING MESSAGE = 'created_at is immutable';
            END IF;
            IF TG_ARGV[0] = 'updated_at' THEN
                NEW.updated_at := pg_catalog.statement_timestamp();
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    for table in ("users", "departments", "topics", "login_sessions"):
        trigger_args = "'updated_at'" if table != "login_sessions" else ""
        op.execute(
            f"""
            CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.{table}
            FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps({trigger_args})
            """
        )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_revoke_changed_user_sessions() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            UPDATE public.login_sessions
            SET revoked_at = pg_catalog.statement_timestamp()
            WHERE user_id = NEW.id AND revoked_at IS NULL;
            RETURN NULL;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER revoke_changed_user_sessions
        AFTER UPDATE OF enabled, role, password_hash ON public.users
        FOR EACH ROW WHEN (
            (OLD.enabled AND NOT NEW.enabled)
            OR OLD.role IS DISTINCT FROM NEW.role
            OR OLD.password_hash IS DISTINCT FROM NEW.password_hash
        )
        EXECUTE FUNCTION public.campusqa_revoke_changed_user_sessions()
        """
    )
    op.execute(
        """
        CREATE FUNCTION public.campusqa_keep_session_revocation() RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at THEN
                RAISE check_violation USING MESSAGE = 'revoked_at is immutable once set';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER keep_session_revocation BEFORE UPDATE OF revoked_at ON public.login_sessions
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_keep_session_revocation()
        """
    )

    op.execute(
        """
        GRANT SELECT ON public.users, public.login_sessions, public.departments, public.topics
        TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT UPDATE (
            failed_count, fail_since, locked_until, nickname, identity_type, avatar_url,
            notify_enabled
        ) ON public.users TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT INSERT (user_id, jti, expires_at, created_at), UPDATE (revoked_at)
        ON public.login_sessions TO campusqa_app
        """
    )
    op.execute(
        """
        GRANT SELECT,
            INSERT (name_digest, failed_count, fail_since, locked_until),
            UPDATE (name_digest, failed_count, fail_since, locked_until)
        ON public.login_attempt_buckets TO campusqa_app
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON public.model_routes TO campusqa_app")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM (VALUES ('SELECT'), ('INSERT'), ('UPDATE')) AS access(privilege)
                WHERE NOT pg_catalog.has_table_privilege(
                    'campusqa_app', 'public.model_routes', privilege
                )
            ) THEN
                RAISE EXCEPTION '迁移角色必须能够为 campusqa_app 授予 model_routes 访问权限';
            END IF;
        END;
        $$
        """
    )
    _revoke_legacy_runtime_role()


def _revoke_legacy_runtime_role() -> None:
    """若旧运行角色仍存在，撤销其对模型路由表与序列的全部授权，不恢复双轨。"""

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'campusqa_runtime') THEN
                REVOKE ALL PRIVILEGES ON TABLE public.model_routes FROM campusqa_runtime;
                REVOKE ALL PRIVILEGES ON SEQUENCE public.model_routes_id_seq FROM campusqa_runtime;
            END IF;
        END;
        $$
        """
    )


def downgrade() -> None:
    # 仅回退 G1 时，A08 的 model_routes 表保持不变，由 campusqa_app 按既有授权继续访问；
    # 不恢复旧运行角色的双轨授权。
    op.execute("DROP TABLE public.login_attempt_buckets")
    op.execute("DROP TABLE public.login_sessions")
    op.execute("DROP TABLE public.topics")
    op.execute("DROP TABLE public.departments")
    op.execute("DROP TABLE public.users")
    op.execute("DROP FUNCTION public.campusqa_keep_session_revocation()")
    op.execute("DROP FUNCTION public.campusqa_revoke_changed_user_sessions()")
    op.execute("DROP FUNCTION public.campusqa_maintain_timestamps()")
