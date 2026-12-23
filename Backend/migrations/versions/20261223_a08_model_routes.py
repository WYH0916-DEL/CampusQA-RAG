"""create model_routes table for FR-A08

Revision ID: 20261223_a08_routes
Revises:
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261223_a08_routes"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_routes",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=True),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "revision",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("provider", sa.String(length=60), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("api_key_ref", sa.String(length=128), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column(
            "health_status",
            sa.Text(),
            server_default=sa.text("'unknown'"),
            nullable=False,
        ),
        sa.Column(
            "enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="model_routes_pkey"),
        sa.UniqueConstraint("name", name="uq_model_routes_name"),
        sa.CheckConstraint("revision > 0", name="ck_model_routes_revision_positive"),
        sa.CheckConstraint("priority > 0", name="ck_model_routes_priority_positive"),
        sa.CheckConstraint(
            "health_status IN ('unknown', 'healthy', 'unhealthy')",
            name="ck_model_routes_health_status",
        ),
        sa.CheckConstraint(
            "provider IN ('openai-compatible')",
            name="ck_model_routes_provider",
        ),
        sa.CheckConstraint(
            "api_key_ref ~ '^[A-Z_][A-Z0-9_]*$'",
            name="ck_model_routes_api_key_ref",
        ),
        sa.CheckConstraint(
            "btrim(name) <> '' AND btrim(model_name) <> ''",
            name="ck_model_routes_text_nonempty",
        ),
        sa.CheckConstraint(
            "btrim(base_url) <> '' AND position('?' in base_url) = 0 "
            "AND position('#' in base_url) = 0 AND position('@' in base_url) = 0",
            name="ck_model_routes_base_url_shape",
        ),
    )
    op.create_index(
        "uq_model_routes_enabled_priority",
        "model_routes",
        ["priority"],
        unique=True,
        postgresql_where=sa.text("enabled = true"),
    )
    op.create_index(
        "ix_model_routes_enabled_priority",
        "model_routes",
        ["enabled", "priority"],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION model_routes_set_updated_at()
        RETURNS trigger AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_model_routes_updated_at
        BEFORE UPDATE ON model_routes
        FOR EACH ROW EXECUTE FUNCTION model_routes_set_updated_at()
        """
    )
    op.execute(
        """
        DO $$
        DECLARE
            runtime_role text := current_setting('campusqa.runtime_role', true);
        BEGIN
            IF runtime_role IS NULL OR runtime_role = '' THEN
                runtime_role := 'campusqa_runtime';
            END IF;
            IF runtime_role ~ '^[a-z_][a-z0-9_]*$'
               AND EXISTS (SELECT 1 FROM pg_roles WHERE rolname = runtime_role) THEN
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON model_routes TO %I',
                    runtime_role
                );
                EXECUTE format(
                    'GRANT USAGE ON SEQUENCE model_routes_id_seq TO %I',
                    runtime_role
                );
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_model_routes_updated_at ON model_routes")
    op.execute("DROP FUNCTION IF EXISTS model_routes_set_updated_at()")
    op.drop_index(
        "ix_model_routes_enabled_priority",
        table_name="model_routes",
    )
    op.drop_index(
        "uq_model_routes_enabled_priority",
        table_name="model_routes",
    )
    op.drop_table("model_routes")
