"""新增对照实验三表及约束/触发器/最小权限（G4-A13，0012_experiment_tables）。"""

from __future__ import annotations

from alembic import op

revision = "0012_experiment_tables"
down_revision = "0011_rag_configs"
branch_labels = None
depends_on = None


_UPGRADE_STATEMENTS = (
    r"""CREATE FUNCTION public.campusqa_array_is_unique(arr text[])
RETURNS boolean
LANGUAGE plpgsql
IMMUTABLE
AS $$
DECLARE
    i integer;
    n integer;
BEGIN
    IF arr IS NULL THEN
        RETURN false;
    END IF;
    n := COALESCE(cardinality(arr), 0);
    FOR i IN 1..n LOOP
        IF arr[i] IS NULL THEN
            RETURN false;
        END IF;
    END LOOP;
    FOR i IN 1..GREATEST(n - 1, 0) LOOP
        IF arr[i] = ANY(arr[i + 1:n]) THEN
            RETURN false;
        END IF;
    END LOOP;
    RETURN true;
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_valid_experiment_frozen_spec(cfg jsonb)
RETURNS boolean
LANGUAGE plpgsql
IMMUTABLE
AS $$
DECLARE
    v_num numeric;
BEGIN
    IF cfg IS NULL OR jsonb_typeof(cfg) <> 'object' THEN
        RETURN false;
    END IF;
    IF NOT (
        cfg ?& ARRAY[
            'schemaVersion', 'blind', 'blindAliasMap', 'corpus', 'models',
            'prompt', 'clarifyRuleVersion', 'configVersionNo', 'configSnapshot',
            'configSource', 'asOf', 'context', 'runOrderSeed', 'runOrder',
            'budget', 'arms', 'rerun'
        ]::text[]
    ) THEN
        RETURN false;
    END IF;
    IF jsonb_typeof(cfg -> 'schemaVersion') <> 'number'
        OR jsonb_typeof(cfg -> 'blind') <> 'boolean'
        OR jsonb_typeof(cfg -> 'blindAliasMap') <> 'object'
        OR jsonb_typeof(cfg -> 'corpus') <> 'object'
        OR jsonb_typeof(cfg -> 'models') <> 'object'
        OR jsonb_typeof(cfg -> 'prompt') <> 'object'
        OR jsonb_typeof(cfg -> 'clarifyRuleVersion') <> 'string'
        OR jsonb_typeof(cfg -> 'configVersionNo') <> 'number'
        OR jsonb_typeof(cfg -> 'configSource') <> 'string'
        OR jsonb_typeof(cfg -> 'asOf') <> 'string'
        OR jsonb_typeof(cfg -> 'runOrderSeed') <> 'number'
        OR jsonb_typeof(cfg -> 'runOrder') <> 'array'
        OR jsonb_typeof(cfg -> 'context') <> 'object'
        OR jsonb_typeof(cfg -> 'budget') <> 'object'
        OR jsonb_typeof(cfg -> 'arms') <> 'object'
        OR jsonb_typeof(cfg -> 'rerun') NOT IN ('object', 'null')
    THEN
        RETURN false;
    END IF;
    v_num := (cfg ->> 'schemaVersion')::numeric;
    IF v_num <> 1 THEN
        RETURN false;
    END IF;
    v_num := (cfg ->> 'configVersionNo')::numeric;
    IF v_num < 1 OR v_num <> floor(v_num) THEN
        RETURN false;
    END IF;
    v_num := (cfg ->> 'runOrderSeed')::numeric;
    IF v_num < 0 OR v_num <> floor(v_num) THEN
        RETURN false;
    END IF;
    IF btrim(cfg ->> 'clarifyRuleVersion') = '' OR btrim(cfg ->> 'configSource') = '' THEN
        RETURN false;
    END IF;
    IF (cfg ->> 'asOf') !~ '^\d{4}-\d{2}-\d{2}$' THEN
        RETURN false;
    END IF;
    IF NOT public.campusqa_valid_rag_config_snapshot(cfg -> 'configSnapshot') THEN
        RETURN false;
    END IF;
    RETURN true;
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_valid_experiment_rating_scores(scores jsonb)
RETURNS boolean
LANGUAGE plpgsql
IMMUTABLE
AS $$
DECLARE
    k text;
    vals jsonb := '{}'::jsonb;
    v numeric;
BEGIN
    IF scores IS NULL OR jsonb_typeof(scores) <> 'object' THEN
        RETURN false;
    END IF;
    IF scores - 'requiredPointsTotal' - 'requiredPointsHit'
        - 'citationPairsTotal' - 'citationPairsCorrect' <> '{}'::jsonb THEN
        RETURN false;
    END IF;
    FOREACH k IN ARRAY (
        ARRAY[
            'requiredPointsTotal', 'requiredPointsHit',
            'citationPairsTotal', 'citationPairsCorrect'
        ]::text[]
    ) LOOP
        IF scores ? k THEN
            IF jsonb_typeof(scores -> k) <> 'number' THEN
                RETURN false;
            END IF;
            v := jsonb_extract_path_text(scores, k)::numeric;
            IF v < 0 OR v > 10000 OR v <> floor(v) THEN
                RETURN false;
            END IF;
            vals := vals || jsonb_build_object(k, v);
        END IF;
    END LOOP;
    IF (vals ? 'requiredPointsHit') THEN
        IF NOT (vals ? 'requiredPointsTotal')
            OR (vals ->> 'requiredPointsHit')::numeric
                > (vals ->> 'requiredPointsTotal')::numeric THEN
            RETURN false;
        END IF;
    END IF;
    IF (vals ? 'citationPairsCorrect') THEN
        IF NOT (vals ? 'citationPairsTotal')
            OR (vals ->> 'citationPairsCorrect')::numeric
                > (vals ->> 'citationPairsTotal')::numeric THEN
            RETURN false;
        END IF;
    END IF;
    RETURN true;
END;
$$""",
    r"""CREATE TABLE public.experiment_runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL DEFAULT 'sandbox',
    status text NOT NULL DEFAULT 'queued',
    question varchar(1000) NOT NULL,
    groups text[] NOT NULL,
    as_of date NOT NULL,
    frozen_spec jsonb NOT NULL,
    parent_run_id bigint,
    estimated_calls integer NOT NULL,
    unlocked_at timestamptz,
    created_by bigint NOT NULL,
    revision integer NOT NULL DEFAULT 1,
    started_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_experiment_runs_parent_run FOREIGN KEY (parent_run_id)
        REFERENCES public.experiment_runs(id) ON DELETE RESTRICT,
    CONSTRAINT fk_experiment_runs_created_by FOREIGN KEY (created_by)
        REFERENCES public.users(id) ON DELETE RESTRICT,
    CONSTRAINT ck_experiment_runs_kind CHECK (kind IN ('sandbox', 'offline')),
    CONSTRAINT ck_experiment_runs_status CHECK (
        status IN ('queued', 'running', 'succeeded', 'partial_failed', 'failed', 'cancelled')
    ),
    CONSTRAINT ck_experiment_runs_question CHECK (
        question = btrim(question) AND char_length(question) BETWEEN 1 AND 1000
    ),
    CONSTRAINT ck_experiment_runs_groups CHECK (
        cardinality(groups) BETWEEN 1 AND 6
        AND array_position(groups, NULL) IS NULL
        AND groups <@ ARRAY['A', 'B', 'C', 'D', 'E', 'F']::text[]
        AND public.campusqa_array_is_unique(groups)
        AND (
            kind <> 'sandbox'
            OR (cardinality(groups) BETWEEN 2 AND 5 AND NOT ('A' = ANY(groups)))
        )
    ),
    CONSTRAINT ck_experiment_runs_as_of CHECK (
        as_of <= (now() AT TIME ZONE 'Asia/Shanghai')::date
    ),
    CONSTRAINT ck_experiment_runs_frozen_spec CHECK (
        public.campusqa_valid_experiment_frozen_spec(frozen_spec)
    ),
    CONSTRAINT ck_experiment_runs_parent_not_self CHECK (
        parent_run_id IS NULL OR parent_run_id <> id
    ),
    CONSTRAINT ck_experiment_runs_estimated_calls CHECK (
        estimated_calls > 0 AND estimated_calls <= 1000
    ),
    CONSTRAINT ck_experiment_runs_unlocked_kind CHECK (
        unlocked_at IS NULL OR (kind = 'offline' AND unlocked_at >= created_at)
    ),
    CONSTRAINT ck_experiment_runs_revision CHECK (revision > 0),
    CONSTRAINT ck_experiment_runs_times CHECK (
        (
            (status IN ('queued', 'running') AND finished_at IS NULL)
            OR (status IN ('succeeded', 'partial_failed', 'failed', 'cancelled')
                AND finished_at IS NOT NULL)
        )
        AND (started_at IS NULL OR started_at >= created_at)
        AND (finished_at IS NULL OR finished_at >= created_at)
    )
)""",
    r"""CREATE INDEX ix_experiment_runs_creator_created
    ON public.experiment_runs (created_by, created_at DESC, id DESC)""",
    r"""CREATE INDEX ix_experiment_runs_status_created
    ON public.experiment_runs (status, created_at DESC, id DESC)""",
    r"""CREATE INDEX ix_experiment_runs_kind_created
    ON public.experiment_runs (kind, created_at DESC, id DESC)""",
    r"""CREATE INDEX ix_experiment_runs_parent_run
    ON public.experiment_runs (parent_run_id) WHERE parent_run_id IS NOT NULL""",
    r"""CREATE TABLE public.experiment_items (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id bigint NOT NULL,
    group_code text NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    outcome text,
    visible_answer text NOT NULL DEFAULT '',
    citations_snapshot jsonb NOT NULL DEFAULT '{}'::jsonb,
    stage_metrics jsonb NOT NULL DEFAULT '{}'::jsonb,
    error_code varchar(80),
    final_verdict text,
    revision integer NOT NULL DEFAULT 1,
    lease_owner uuid,
    lease_until timestamptz,
    attempt_count integer NOT NULL DEFAULT 0,
    started_at timestamptz,
    finished_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_experiment_items_run_id FOREIGN KEY (run_id)
        REFERENCES public.experiment_runs(id) ON DELETE RESTRICT,
    CONSTRAINT uq_experiment_items_run_group UNIQUE (run_id, group_code),
    CONSTRAINT ck_experiment_items_group_code CHECK (
        group_code IN ('A', 'B', 'C', 'D', 'E', 'F')
    ),
    CONSTRAINT ck_experiment_items_status CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
    ),
    CONSTRAINT ck_experiment_items_outcome_values CHECK (
        outcome IS NULL
        OR outcome IN ('answered', 'partial', 'clarify', 'refused', 'unsupported')
    ),
    CONSTRAINT ck_experiment_items_outcome_status CHECK (
        (outcome IS NOT NULL) = (status = 'succeeded')
    ),
    CONSTRAINT ck_experiment_items_error_code CHECK (
        (status = 'failed' AND error_code IS NOT NULL
            AND error_code ~ '^[A-Z][A-Z0-9_]*$')
        OR (status <> 'failed' AND error_code IS NULL)
    ),
    CONSTRAINT ck_experiment_items_visible_answer CHECK (
        status <> 'succeeded' OR btrim(visible_answer) <> ''
    ),
    CONSTRAINT ck_experiment_items_json_shapes CHECK (
        jsonb_typeof(citations_snapshot) = 'object'
        AND jsonb_typeof(stage_metrics) = 'object'
    ),
    CONSTRAINT ck_experiment_items_final_verdict CHECK (
        final_verdict IS NULL
        OR (final_verdict IN ('correct', 'partial', 'incorrect', 'ungrounded')
            AND status = 'succeeded')
    ),
    CONSTRAINT ck_experiment_items_revision CHECK (revision > 0),
    CONSTRAINT ck_experiment_items_attempt_count CHECK (attempt_count >= 0),
    CONSTRAINT ck_experiment_items_lease CHECK (
        (status = 'running' AND lease_owner IS NOT NULL AND lease_until IS NOT NULL)
        OR (status <> 'running' AND lease_owner IS NULL AND lease_until IS NULL)
    ),
    CONSTRAINT ck_experiment_items_times CHECK (
        (
            (status IN ('queued', 'running') AND finished_at IS NULL)
            OR (status IN ('succeeded', 'failed', 'cancelled')
                AND finished_at IS NOT NULL)
        )
        AND (started_at IS NULL OR started_at >= created_at)
        AND (finished_at IS NULL OR finished_at >= created_at)
    )
)""",
    r"""CREATE INDEX ix_experiment_items_queued_global
    ON public.experiment_items (created_at ASC, id ASC) WHERE status = 'queued'""",
    r"""CREATE INDEX ix_experiment_items_running_lease
    ON public.experiment_items (lease_until ASC, id ASC) WHERE status = 'running'""",
    r"""CREATE TABLE public.experiment_ratings (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id bigint NOT NULL,
    reviewer_id bigint NOT NULL,
    verdict text NOT NULL,
    reason varchar(1000) NOT NULL,
    scores jsonb,
    revision integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_experiment_ratings_item FOREIGN KEY (item_id)
        REFERENCES public.experiment_items(id) ON DELETE RESTRICT,
    CONSTRAINT fk_experiment_ratings_reviewer FOREIGN KEY (reviewer_id)
        REFERENCES public.users(id) ON DELETE RESTRICT,
    CONSTRAINT uq_experiment_ratings_item_reviewer UNIQUE (item_id, reviewer_id),
    CONSTRAINT ck_experiment_ratings_verdict CHECK (
        verdict IN ('correct', 'partial', 'incorrect', 'ungrounded')
    ),
    CONSTRAINT ck_experiment_ratings_reason CHECK (
        reason = btrim(reason) AND char_length(reason) BETWEEN 1 AND 1000
    ),
    CONSTRAINT ck_experiment_ratings_scores CHECK (
        scores IS NULL OR public.campusqa_valid_experiment_rating_scores(scores)
    ),
    CONSTRAINT ck_experiment_ratings_revision CHECK (revision > 0)
)""",
    r"""CREATE FUNCTION public.campusqa_guard_experiment_run_update()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.kind IS DISTINCT FROM OLD.kind
        OR NEW.question IS DISTINCT FROM OLD.question
        OR NEW.groups IS DISTINCT FROM OLD.groups
        OR NEW.as_of IS DISTINCT FROM OLD.as_of
        OR NEW.frozen_spec IS DISTINCT FROM OLD.frozen_spec
        OR NEW.parent_run_id IS DISTINCT FROM OLD.parent_run_id
        OR NEW.estimated_calls IS DISTINCT FROM OLD.estimated_calls
        OR NEW.created_by IS DISTINCT FROM OLD.created_by THEN
        RAISE check_violation USING MESSAGE =
            'experiment run identity and frozen columns are immutable';
    END IF;

    IF NEW.unlocked_at IS DISTINCT FROM OLD.unlocked_at THEN
        IF OLD.unlocked_at IS NOT NULL
            OR NEW.unlocked_at IS NULL
            OR NEW.kind <> 'offline' THEN
            RAISE check_violation USING MESSAGE =
                'unlocked_at only allows one-way NULL to timestamp on offline runs';
        END IF;
    END IF;

    IF NOT (
        NEW.status = OLD.status
        OR (OLD.status = 'queued' AND NEW.status IN ('running', 'cancelled'))
        OR (OLD.status = 'running'
            AND NEW.status IN ('succeeded', 'partial_failed', 'failed', 'cancelled'))
    ) THEN
        RAISE check_violation USING MESSAGE = 'invalid experiment run status transition';
    END IF;

    IF OLD.started_at IS NOT NULL
        AND NEW.started_at IS DISTINCT FROM OLD.started_at THEN
        RAISE check_violation USING MESSAGE = 'experiment run started_at is immutable once set';
    END IF;
    IF OLD.finished_at IS NOT NULL
        AND NEW.finished_at IS DISTINCT FROM OLD.finished_at THEN
        RAISE check_violation USING MESSAGE = 'experiment run finished_at is immutable once set';
    END IF;
    IF NEW.revision < OLD.revision THEN
        RAISE check_violation USING MESSAGE = 'experiment run revision must be non-decreasing';
    END IF;
    RETURN NEW;
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_guard_experiment_item_update()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.run_id IS DISTINCT FROM OLD.run_id
        OR NEW.group_code IS DISTINCT FROM OLD.group_code THEN
        RAISE check_violation USING MESSAGE = 'experiment item identity columns are immutable';
    END IF;

    IF OLD.started_at IS NOT NULL
        AND NEW.started_at IS DISTINCT FROM OLD.started_at THEN
        RAISE check_violation USING MESSAGE = 'experiment item started_at is immutable once set';
    END IF;
    IF OLD.finished_at IS NOT NULL
        AND NEW.finished_at IS DISTINCT FROM OLD.finished_at THEN
        RAISE check_violation USING MESSAGE = 'experiment item finished_at is immutable once set';
    END IF;

    IF NEW.final_verdict IS DISTINCT FROM OLD.final_verdict THEN
        IF OLD.final_verdict IS NOT NULL
            OR NEW.final_verdict IS NULL
            OR OLD.status <> 'succeeded'
            OR NEW.status <> 'succeeded'
            OR NEW.outcome IS DISTINCT FROM OLD.outcome
            OR NEW.visible_answer IS DISTINCT FROM OLD.visible_answer
            OR NEW.citations_snapshot IS DISTINCT FROM OLD.citations_snapshot
            OR NEW.stage_metrics IS DISTINCT FROM OLD.stage_metrics
            OR NEW.error_code IS DISTINCT FROM OLD.error_code
            OR NEW.revision <> OLD.revision + 1 THEN
            RAISE check_violation USING MESSAGE =
                'final_verdict allows only one-time arbitration write ' ||
            'on succeeded item';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.status IN ('succeeded', 'failed', 'cancelled') THEN
        IF NEW.status IS DISTINCT FROM OLD.status
            OR NEW.outcome IS DISTINCT FROM OLD.outcome
            OR NEW.visible_answer IS DISTINCT FROM OLD.visible_answer
            OR NEW.citations_snapshot IS DISTINCT FROM OLD.citations_snapshot
            OR NEW.stage_metrics IS DISTINCT FROM OLD.stage_metrics
            OR NEW.error_code IS DISTINCT FROM OLD.error_code
            OR NEW.attempt_count IS DISTINCT FROM OLD.attempt_count
            OR NEW.lease_owner IS DISTINCT FROM OLD.lease_owner
            OR NEW.lease_until IS DISTINCT FROM OLD.lease_until
            OR NEW.revision IS DISTINCT FROM OLD.revision THEN
            RAISE check_violation USING MESSAGE = 'terminal experiment item is immutable';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.status = 'queued' AND NEW.status NOT IN ('queued', 'running', 'cancelled') THEN
        RAISE check_violation USING MESSAGE = 'invalid queued experiment item transition';
    END IF;
    IF OLD.status = 'running'
        AND NEW.status NOT IN ('running', 'succeeded', 'failed', 'cancelled')
    THEN
        RAISE check_violation USING MESSAGE = 'invalid running experiment item transition';
    END IF;
    IF NEW.revision < OLD.revision THEN
        RAISE check_violation USING MESSAGE = 'experiment item revision must be non-decreasing';
    END IF;
    RETURN NEW;
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_guard_experiment_rating_update()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.id IS DISTINCT FROM OLD.id
        OR NEW.item_id IS DISTINCT FROM OLD.item_id
        OR NEW.reviewer_id IS DISTINCT FROM OLD.reviewer_id THEN
        RAISE check_violation USING MESSAGE = 'experiment rating identity columns are immutable';
    END IF;
    IF NEW.revision <> OLD.revision + 1 THEN
        RAISE check_violation USING MESSAGE = 'experiment rating update must increment revision';
    END IF;
    RETURN NEW;
END;
$$""",
    r"""CREATE FUNCTION public.campusqa_validate_experiment_item_parent()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    parent_row RECORD;
BEGIN
    SELECT kind, groups INTO parent_row
    FROM public.experiment_runs
    WHERE id = NEW.run_id;
    IF NOT FOUND THEN
        RAISE check_violation USING MESSAGE = 'experiment item parent run does not exist';
    END IF;
    IF NOT (NEW.group_code = ANY(parent_row.groups)) THEN
        RAISE check_violation USING MESSAGE = 'experiment item group must belong to run groups';
    END IF;
    IF parent_row.kind = 'sandbox' AND NEW.group_code = 'A' THEN
        RAISE check_violation USING MESSAGE = 'sandbox experiment item cannot be group A';
    END IF;
    RETURN NEW;
END;
$$""",
    r"""CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.experiment_runs
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')""",
    r"""CREATE TRIGGER guard_experiment_run_update BEFORE UPDATE ON public.experiment_runs
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_experiment_run_update()""",
    r"""CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.experiment_items
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')""",
    r"""CREATE TRIGGER guard_experiment_item_update BEFORE UPDATE ON public.experiment_items
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_experiment_item_update()""",
    r"""CREATE TRIGGER validate_experiment_item_parent
    BEFORE INSERT OR UPDATE ON public.experiment_items
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_validate_experiment_item_parent()""",
    r"""CREATE TRIGGER maintain_timestamps BEFORE UPDATE ON public.experiment_ratings
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_maintain_timestamps('updated_at')""",
    r"""CREATE TRIGGER guard_experiment_rating_update BEFORE UPDATE ON public.experiment_ratings
    FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_experiment_rating_update()""",
    r"""GRANT SELECT ON public.experiment_runs, public.experiment_items, public.experiment_ratings
    TO campusqa_app""",
    r"""GRANT INSERT (
    kind, status, question, groups, as_of, frozen_spec, parent_run_id,
    estimated_calls, created_by, started_at, finished_at, revision
) ON public.experiment_runs TO campusqa_app""",
    r"""GRANT UPDATE (status, started_at, finished_at, unlocked_at, revision)
    ON public.experiment_runs TO campusqa_app""",
    r"""GRANT INSERT (
    run_id, group_code, status, outcome, visible_answer, citations_snapshot,
    stage_metrics, error_code, final_verdict, revision, lease_owner, lease_until,
    attempt_count, started_at, finished_at
) ON public.experiment_items TO campusqa_app""",
    r"""GRANT UPDATE (
    status, outcome, visible_answer, citations_snapshot, stage_metrics, error_code,
    final_verdict, revision, lease_owner, lease_until, attempt_count, started_at, finished_at
) ON public.experiment_items TO campusqa_app""",
    r"""GRANT INSERT (item_id, reviewer_id, verdict, reason, scores, revision)
    ON public.experiment_ratings TO campusqa_app""",
    r"""GRANT UPDATE (verdict, reason, scores, revision)
    ON public.experiment_ratings TO campusqa_app""",
    r"""GRANT USAGE, SELECT ON SEQUENCE
    public.experiment_runs_id_seq,
    public.experiment_items_id_seq,
    public.experiment_ratings_id_seq
TO campusqa_app""",
)


_DOWNGRADE_STATEMENTS = (
    r"""DROP TRIGGER IF EXISTS validate_experiment_item_parent ON public.experiment_items""",
    r"""DROP TRIGGER IF EXISTS guard_experiment_item_update ON public.experiment_items""",
    r"""DROP TRIGGER IF EXISTS maintain_timestamps ON public.experiment_items""",
    r"""DROP TRIGGER IF EXISTS guard_experiment_run_update ON public.experiment_runs""",
    r"""DROP TRIGGER IF EXISTS maintain_timestamps ON public.experiment_runs""",
    r"""DROP TRIGGER IF EXISTS guard_experiment_rating_update ON public.experiment_ratings""",
    r"""DROP TRIGGER IF EXISTS maintain_timestamps ON public.experiment_ratings""",
    r"""DROP TABLE IF EXISTS public.experiment_ratings""",
    r"""DROP TABLE IF EXISTS public.experiment_items""",
    r"""DROP TABLE IF EXISTS public.experiment_runs""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_validate_experiment_item_parent()""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_guard_experiment_item_update()""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_guard_experiment_run_update()""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_guard_experiment_rating_update()""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_valid_experiment_rating_scores(jsonb)""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_valid_experiment_frozen_spec(jsonb)""",
    r"""DROP FUNCTION IF EXISTS public.campusqa_array_is_unique(text[])""",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    for statement in _UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    for statement in _DOWNGRADE_STATEMENTS:
        op.execute(statement)
