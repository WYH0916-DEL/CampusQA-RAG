"""A07 检索参数配置快照与七键字典两表（D-03，API-070/071）。

字段依据基线附录 B.2 与 05 数据字典：
- rag_config_versions：整组七键 JSON 快照，集合级 version_no 全局正数唯一，部分唯一索引至多一行 is_active；
- rag_config_values：七键字典（键名、默认值、类型、上下界与说明），仅由迁移维护，应用只读；
- 列级最小权限：campusqa_app 仅可 SELECT、按白名单列 INSERT 新版本、UPDATE is_active 下架旧激活行。
"""

from alembic import op

revision = "0011_rag_configs"
down_revision = "0009_standard_questions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 不可变 CHECK 校验函数：先做 jsonb 类型判断再转数值，plpgsql IF 短路避免转换异常。
    op.execute(
        """
        CREATE FUNCTION public.campusqa_valid_rag_config_snapshot(cfg jsonb)
        RETURNS boolean
        LANGUAGE plpgsql
        IMMUTABLE
        AS $$
        DECLARE
            v_top_k numeric;
            v_ctx numeric;
            v_sim numeric;
            v_rerank numeric;
            v_faq numeric;
            v_temp numeric;
        BEGIN
            IF cfg IS NULL OR jsonb_typeof(cfg) <> 'object' THEN
                RETURN false;
            END IF;
            IF NOT (
                cfg ?& ARRAY[
                    'topK', 'similarityThreshold', 'rerankThreshold',
                    'rerankEnabled', 'faqHitThreshold', 'contextTurns', 'temperature'
                ]::text[]
            ) THEN
                RETURN false;
            END IF;
            IF cfg
                - 'topK' - 'similarityThreshold' - 'rerankThreshold'
                - 'rerankEnabled' - 'faqHitThreshold' - 'contextTurns' - 'temperature'
                <> '{}'::jsonb THEN
                RETURN false;
            END IF;
            IF jsonb_typeof(cfg -> 'topK') <> 'number'
                OR jsonb_typeof(cfg -> 'similarityThreshold') <> 'number'
                OR jsonb_typeof(cfg -> 'rerankThreshold') <> 'number'
                OR jsonb_typeof(cfg -> 'faqHitThreshold') <> 'number'
                OR jsonb_typeof(cfg -> 'contextTurns') <> 'number'
                OR jsonb_typeof(cfg -> 'temperature') <> 'number'
                OR jsonb_typeof(cfg -> 'rerankEnabled') <> 'boolean'
            THEN
                RETURN false;
            END IF;
            v_top_k := (cfg ->> 'topK')::numeric;
            v_ctx := (cfg ->> 'contextTurns')::numeric;
            v_sim := (cfg ->> 'similarityThreshold')::numeric;
            v_rerank := (cfg ->> 'rerankThreshold')::numeric;
            v_faq := (cfg ->> 'faqHitThreshold')::numeric;
            v_temp := (cfg ->> 'temperature')::numeric;
            IF v_top_k < 1 OR v_top_k > 20 OR v_top_k <> floor(v_top_k) THEN
                RETURN false;
            END IF;
            IF v_ctx < 0 OR v_ctx > 10 OR v_ctx <> floor(v_ctx) THEN
                RETURN false;
            END IF;
            IF v_sim < 0 OR v_sim > 1
                OR v_rerank < 0 OR v_rerank > 1
                OR v_faq < 0 OR v_faq > 1
            THEN
                RETURN false;
            END IF;
            IF v_temp < 0 OR v_temp > 2 THEN
                RETURN false;
            END IF;
            RETURN true;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE TABLE public.rag_config_values (
            config_key varchar(40) PRIMARY KEY,
            value_type varchar(16) NOT NULL,
            default_value jsonb NOT NULL,
            min_value numeric(8,3),
            max_value numeric(8,3),
            description text NOT NULL,
            sort_order smallint NOT NULL,
            CONSTRAINT ck_rag_config_values_key CHECK (
                config_key IN (
                    'topK', 'similarityThreshold', 'rerankThreshold',
                    'rerankEnabled', 'faqHitThreshold', 'contextTurns', 'temperature'
                )
            ),
            CONSTRAINT ck_rag_config_values_type CHECK (
                value_type IN ('integer', 'float', 'boolean')
            ),
            CONSTRAINT ck_rag_config_values_default_type CHECK (
                (value_type = 'boolean' AND jsonb_typeof(default_value) = 'boolean')
                OR (value_type IN ('integer', 'float') AND jsonb_typeof(default_value) = 'number')
            ),
            CONSTRAINT ck_rag_config_values_bounds CHECK (
                (min_value IS NULL AND max_value IS NULL)
                OR (min_value IS NOT NULL AND max_value IS NOT NULL AND min_value <= max_value)
            ),
            CONSTRAINT ck_rag_config_values_description CHECK (btrim(description) <> ''),
            CONSTRAINT ck_rag_config_values_sort_order CHECK (sort_order > 0)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE public.rag_config_versions (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            version_no integer NOT NULL,
            config_snapshot jsonb NOT NULL,
            is_active boolean NOT NULL DEFAULT false,
            change_reason varchar(300) NOT NULL,
            created_by bigint REFERENCES public.users(id) ON DELETE RESTRICT,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_rag_config_versions_version_no UNIQUE (version_no),
            CONSTRAINT ck_rag_config_versions_version_positive CHECK (version_no > 0),
            CONSTRAINT ck_rag_config_versions_snapshot CHECK (
                public.campusqa_valid_rag_config_snapshot(config_snapshot)
            ),
            CONSTRAINT ck_rag_config_versions_reason CHECK (btrim(change_reason) <> '')
        )
        """
    )

    op.execute(
        """
        CREATE UNIQUE INDEX uq_rag_config_versions_active
        ON public.rag_config_versions (is_active)
        WHERE is_active
        """
    )
    op.execute(
        "CREATE INDEX ix_rag_config_versions_created_at "
        "ON public.rag_config_versions (created_at DESC, id DESC)"
    )

    op.execute(
        """
        CREATE FUNCTION public.campusqa_guard_rag_config_snapshot_update()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
                OR NEW.version_no IS DISTINCT FROM OLD.version_no
                OR NEW.config_snapshot IS DISTINCT FROM OLD.config_snapshot
                OR NEW.change_reason IS DISTINCT FROM OLD.change_reason
                OR NEW.created_by IS DISTINCT FROM OLD.created_by
                OR NEW.created_at IS DISTINCT FROM OLD.created_at
            THEN
                RAISE check_violation USING MESSAGE =
                    'rag config snapshot is immutable; only is_active may change';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_rag_config_versions_guard_update
        BEFORE UPDATE ON public.rag_config_versions
        FOR EACH ROW EXECUTE FUNCTION public.campusqa_guard_rag_config_snapshot_update()
        """
    )

    op.execute(
        """
        INSERT INTO public.rag_config_values
            (config_key, value_type, default_value, min_value, max_value, description, sort_order)
        VALUES
            ('topK', 'integer', '5'::jsonb, 1, 20, '最终送给大模型的最大证据块数，入模证据条数上限', 1),
            ('similarityThreshold', 'float', '0.45'::jsonb, 0, 1, '向量路余弦相似度下限', 2),
            ('rerankThreshold', 'float', '0.35'::jsonb, 0, 1, '重排相关分下限，仅在开启重排时生效', 3),
            ('rerankEnabled', 'boolean', 'true'::jsonb, NULL, NULL, '是否启用重排，关闭时保留阈值配置', 4),
            ('faqHitThreshold', 'float', '0.92'::jsonb, 0, 1, 'FAQ 近似匹配相似度门槛，先精确匹配再比阈值', 5),
            ('contextTurns', 'integer', '5'::jsonb, 0, 10, '携带的最近成功对话轮数，0 表示不继承历史', 6),
            ('temperature', 'float', '0.2'::jsonb, 0, 2, '生成采样温度，须在当前供应商支持范围内', 7)
        """
    )

    op.execute(
        """
        INSERT INTO public.rag_config_versions
            (version_no, config_snapshot, is_active, change_reason, created_by)
        VALUES (
            1,
            jsonb_build_object(
                'topK', 5,
                'similarityThreshold', 0.45,
                'rerankThreshold', 0.35,
                'rerankEnabled', true,
                'faqHitThreshold', 0.92,
                'contextTurns', 5,
                'temperature', 0.2
            ),
            true,
            '初始化默认 A07 配置快照',
            NULL
        )
        """
    )

    op.execute(
        "GRANT SELECT ON public.rag_config_versions, public.rag_config_values TO campusqa_app"
    )
    op.execute(
        "GRANT INSERT (version_no, config_snapshot, is_active, change_reason, created_by) "
        "ON public.rag_config_versions TO campusqa_app"
    )
    op.execute(
        "GRANT UPDATE (is_active) ON public.rag_config_versions TO campusqa_app"
    )
    op.execute(
        "GRANT USAGE, SELECT ON SEQUENCE public.rag_config_versions_id_seq TO campusqa_app"
    )


def downgrade() -> None:
    # 先删带 CHECK 引用校验函数的表，再删触发器函数与校验函数；审计表历史行不随本表删除。
    op.execute("DROP TABLE IF EXISTS public.rag_config_versions")
    op.execute("DROP TABLE IF EXISTS public.rag_config_values")
    op.execute(
        "DROP FUNCTION IF EXISTS public.campusqa_guard_rag_config_snapshot_update()"
    )
    op.execute("DROP FUNCTION IF EXISTS public.campusqa_valid_rag_config_snapshot(jsonb)")
