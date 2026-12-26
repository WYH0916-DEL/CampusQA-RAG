"""向量空间切换影子列、单行激活指针与重算批次表（G3-A，0013_embedding_space_switch）。"""

from __future__ import annotations

from alembic import op

revision = "0013_embedding_space_switch"
down_revision = "0012_experiment_tables"
branch_labels = None
depends_on = None


_UPGRADE_STATEMENTS = (
    r"""ALTER TABLE public.chunks
    ADD COLUMN shadow_embedding public.vector(1024),
    ADD COLUMN shadow_embedding_model varchar(100)""",
    r"""ALTER TABLE public.chunks
    ADD CONSTRAINT ck_chunks_shadow_embedding_pair
    CHECK ((shadow_embedding IS NULL) = (shadow_embedding_model IS NULL))""",
    r"""CREATE TABLE public.embedding_space_state (
        id smallint PRIMARY KEY DEFAULT 1,
        active_model_id varchar(100) NOT NULL,
        standby_model_id varchar(100),
        status varchar(24) NOT NULL DEFAULT 'stable',
        revision integer NOT NULL DEFAULT 1,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_embedding_space_state_id CHECK (id = 1),
        CONSTRAINT ck_embedding_space_state_status CHECK (
            status IN ('stable', 'building', 'ready_to_switch')
        ),
        CONSTRAINT ck_embedding_space_state_revision CHECK (revision > 0),
        CONSTRAINT ck_embedding_space_state_models_distinct CHECK (
            standby_model_id IS NULL OR standby_model_id <> active_model_id
        )
    )""",
    r"""INSERT INTO public.embedding_space_state (id, active_model_id, status)
    VALUES (1, 'local-hash-v1', 'stable')""",
    r"""CREATE TABLE public.embedding_rebuild_batches (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        source_model_id varchar(100) NOT NULL,
        target_model_id varchar(100) NOT NULL,
        status varchar(20) NOT NULL DEFAULT 'running',
        total_chunks integer NOT NULL DEFAULT 0,
        probe_report jsonb NOT NULL DEFAULT '{}'::jsonb,
        revision integer NOT NULL DEFAULT 1,
        created_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        completed_at timestamptz NULL,
        CONSTRAINT ck_embedding_batches_models_distinct CHECK (
            target_model_id <> source_model_id
        ),
        CONSTRAINT ck_embedding_batches_status CHECK (
            status IN ('running', 'ready', 'completed', 'cancelled')
        ),
        CONSTRAINT ck_embedding_batches_total CHECK (total_chunks >= 0),
        CONSTRAINT ck_embedding_batches_probe_object CHECK (jsonb_typeof(probe_report) = 'object'),
        CONSTRAINT ck_embedding_batches_revision CHECK (revision > 0)
    )""",
    r"""CREATE UNIQUE INDEX uq_embedding_rebuild_batches_active
    ON public.embedding_rebuild_batches ((1))
    WHERE status IN ('running', 'ready')""",
    r"""CREATE FUNCTION public.campusqa_forbid_embedding_space_change()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE check_violation USING MESSAGE = 'embedding_space_state singleton cannot be deleted';
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_guard_embedding_space_state()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id OR NEW.revision <> OLD.revision + 1 THEN
        RAISE check_violation USING MESSAGE = 'embedding_space_state revision/id invalid';
    END IF;
    IF NOT (
        (OLD.status = NEW.status)
        OR (OLD.status = 'stable' AND NEW.status = 'building')
        OR (OLD.status = 'building' AND NEW.status IN ('ready_to_switch', 'stable'))
        OR (OLD.status = 'ready_to_switch' AND NEW.status IN ('building', 'stable'))
    ) THEN
        RAISE check_violation USING MESSAGE = 'embedding_space_state illegal status transition';
    END IF;
    RETURN NEW;
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_guard_embedding_rebuild_batch()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.status IN ('completed', 'cancelled') THEN
        RAISE check_violation USING MESSAGE = 'terminal embedding rebuild batch is immutable';
    END IF;
    IF NEW.id IS DISTINCT FROM OLD.id
       OR NEW.source_model_id IS DISTINCT FROM OLD.source_model_id
       OR NEW.target_model_id IS DISTINCT FROM OLD.target_model_id
       OR NEW.created_by IS DISTINCT FROM OLD.created_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE check_violation USING MESSAGE = 'embedding rebuild batch identity fields immutable';
    END IF;
    IF NEW.revision <> OLD.revision + 1 THEN
        RAISE check_violation USING MESSAGE = 'embedding rebuild batch revision must +1';
    END IF;
    IF NOT (
        (OLD.status = 'running' AND NEW.status IN ('running', 'ready', 'cancelled'))
        OR (OLD.status = 'ready' AND NEW.status IN ('running', 'ready', 'completed', 'cancelled'))
    ) THEN
        RAISE check_violation USING MESSAGE = 'embedding rebuild batch illegal status transition';
    END IF;
    RETURN NEW;
END;
$$""",
    r"""CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.embedding_space_state
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')""",
    r"""CREATE TRIGGER guard_embedding_space_state BEFORE UPDATE ON public.embedding_space_state
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_embedding_space_state()""",
    r"""CREATE TRIGGER forbid_embedding_space_delete BEFORE DELETE ON public.embedding_space_state
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_forbid_embedding_space_change()""",
    r"""CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.embedding_rebuild_batches
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')""",
    r"""CREATE TRIGGER guard_embedding_rebuild_batch BEFORE UPDATE
    ON public.embedding_rebuild_batches
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_embedding_rebuild_batch()""",
    r"""GRANT SELECT ON public.embedding_space_state TO campusqa_app""",
    r"""GRANT UPDATE (active_model_id, standby_model_id, status, revision)
    ON public.embedding_space_state TO campusqa_app""",
    r"""GRANT SELECT ON public.embedding_rebuild_batches TO campusqa_app""",
    r"""GRANT INSERT (
    source_model_id, target_model_id, status, total_chunks, probe_report,
    revision, created_by, completed_at
) ON public.embedding_rebuild_batches TO campusqa_app""",
    r"""GRANT UPDATE (status, total_chunks, probe_report, revision, completed_at)
    ON public.embedding_rebuild_batches TO campusqa_app""",
    r"""GRANT USAGE, SELECT ON SEQUENCE public.embedding_rebuild_batches_id_seq TO campusqa_app""",
)


_DOWNGRADE_STATEMENTS = (
    r"""DROP TRIGGER IF EXISTS guard_embedding_rebuild_batch ON public.embedding_rebuild_batches""",
    r"""DROP TRIGGER IF EXISTS maintain_timestamps ON public.embedding_rebuild_batches""",
    r"""DROP TRIGGER IF EXISTS forbid_embedding_space_delete ON public.embedding_space_state""",
    r"""DROP TRIGGER IF EXISTS guard_embedding_space_state ON public.embedding_space_state""",
    r"""DROP TRIGGER IF EXISTS maintain_timestamps ON public.embedding_space_state""",
    r"""DROP TABLE IF EXISTS public.embedding_rebuild_batches""",
    r"""DROP TABLE IF EXISTS public.embedding_space_state""",
    r"""ALTER TABLE public.chunks DROP CONSTRAINT IF EXISTS ck_chunks_shadow_embedding_pair""",
    r"""ALTER TABLE public.chunks
    DROP COLUMN IF EXISTS shadow_embedding,
    DROP COLUMN IF EXISTS shadow_embedding_model""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_guard_embedding_rebuild_batch()""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_guard_embedding_space_state()""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_forbid_embedding_space_change()""",
)


def upgrade() -> None:
    for statement in _UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in _DOWNGRADE_STATEMENTS:
        op.execute(statement)
