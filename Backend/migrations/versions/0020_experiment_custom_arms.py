"""允许实验台 customArms 真实 armKey 落库（G4-A13 #202，不新增列）。"""

from __future__ import annotations

from alembic import op

revision = "0020_experiment_custom_arms"
down_revision = "0019_doc_page_confirm"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # CHECK 约束不得含子查询：用 array_to_string + 锚定正则同时校验全部 armKey
    # 并拒绝元素内嵌逗号绕过；非 sandbox 保持 0012 原 A～F 口径。
    op.execute(
        r"""ALTER TABLE public.experiment_runs
        DROP CONSTRAINT ck_experiment_runs_groups"""
    )
    op.execute(
        r"""ALTER TABLE public.experiment_runs
        ADD CONSTRAINT ck_experiment_runs_groups CHECK (
            CASE
                WHEN kind <> 'sandbox' THEN
                    cardinality(groups) BETWEEN 1 AND 6
                    AND array_position(groups, NULL) IS NULL
                    AND groups <@ ARRAY['A','B','C','D','E','F']::text[]
                    AND public.campusqa_array_is_unique(groups)
                ELSE
                    (
                        cardinality(groups) BETWEEN 2 AND 5
                        AND array_position(groups, NULL) IS NULL
                        AND groups <@ ARRAY['B','C','D','E','F']::text[]
                        AND public.campusqa_array_is_unique(groups)
                    )
                    OR (
                        cardinality(groups) BETWEEN 2 AND 6
                        AND array_position(groups, NULL) IS NULL
                        AND public.campusqa_array_is_unique(groups)
                        AND array_to_string(groups, ',') ~
                            '^[a-z][a-z0-9_-]{1,31}(,[a-z][a-z0-9_-]{1,31})*$'
                    )
            END
        )"""
    )
    op.execute(
        r"""ALTER TABLE public.experiment_items
        DROP CONSTRAINT ck_experiment_items_group_code"""
    )
    op.execute(
        r"""ALTER TABLE public.experiment_items
        ADD CONSTRAINT ck_experiment_items_group_code CHECK (
            group_code IN ('A', 'B', 'C', 'D', 'E', 'F')
            OR group_code ~ '^[a-z][a-z0-9_-]{1,31}$'
        )"""
    )


def downgrade() -> None:
    # 若库内已有 custom 行，恢复 0012 窄 CHECK 会按预期失败并保护数据；
    # 无 custom 行时可正常回退到 0019_doc_page_confirm。
    op.execute(
        r"""ALTER TABLE public.experiment_items
        DROP CONSTRAINT ck_experiment_items_group_code"""
    )
    op.execute(
        r"""ALTER TABLE public.experiment_items
        ADD CONSTRAINT ck_experiment_items_group_code CHECK (
            group_code IN ('A', 'B', 'C', 'D', 'E', 'F')
        )"""
    )
    op.execute(
        r"""ALTER TABLE public.experiment_runs
        DROP CONSTRAINT ck_experiment_runs_groups"""
    )
    op.execute(
        r"""ALTER TABLE public.experiment_runs
        ADD CONSTRAINT ck_experiment_runs_groups CHECK (
            cardinality(groups) BETWEEN 1 AND 6
            AND array_position(groups, NULL) IS NULL
            AND groups <@ ARRAY['A', 'B', 'C', 'D', 'E', 'F']::text[]
            AND public.campusqa_array_is_unique(groups)
            AND (
                kind <> 'sandbox'
                OR (
                    cardinality(groups) BETWEEN 2 AND 5
                    AND NOT ('A' = ANY(groups))
                )
            )
        )"""
    )
