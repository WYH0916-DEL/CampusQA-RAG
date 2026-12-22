-- ============================================================================
-- G1-D 表约束草稿（交给梁展榕并入正式迁移）
-- 依据：《05 数据库设计与数据字典》v3.0、《04 前后端接口契约》v3.0
-- 覆盖：users 相关列、corrections、favorites、notifications
-- 说明：这是草稿，不是可直接执行的迁移脚本；正式迁移由梁展榕合并、
--       统一命名风格与触发器（updated_at）后落到 backend/migrations。
-- ============================================================================

-- ----------------------------------------------------------------------------
-- 0) users：本模块依赖的列（FR-U10）
--    role 专管权限，identity_type 只影响政策适用性判断，两者读写路径必须分离。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username        varchar(64)  NOT NULL,
    password_hash   text         NOT NULL,
    role            text         NOT NULL DEFAULT 'user'
                                 CHECK (role IN ('user', 'admin')),
    identity_type   text         NOT NULL DEFAULT 'unset'
                                 CHECK (identity_type IN ('undergraduate', 'graduate', 'staff', 'unset')),
    nickname        varchar(40)  NOT NULL,
    avatar_url      varchar(512),
    notify_enabled  boolean      NOT NULL DEFAULT true,
    enabled         boolean      NOT NULL DEFAULT true,
    failed_count    integer      NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    fail_since      timestamptz,
    locked_until    timestamptz,
    created_at      timestamptz  NOT NULL DEFAULT now(),
    updated_at      timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT uq_users_username_lower UNIQUE (lower(username))
);

-- 接口口径：昵称去首尾空白后 2～20 字（AC-U10）。05 册列宽 varchar(40) 留有余量，
-- 这里按接口口径加检查约束；若担心历史数据/演示昵称超长，可与曾谞炫确认后放宽。
ALTER TABLE users
    ADD CONSTRAINT ck_users_nickname_len
    CHECK (char_length(btrim(nickname)) BETWEEN 2 AND 20);

-- ----------------------------------------------------------------------------
-- 1) corrections：用户纠错（FR-U07）
--    - 初始 status=pending；handle* 与 resolution 只能在 accepted/rejected 时填写
--      （由梁展榕的 PATCH /admin/corrections/{id} 写入）；
--    - “user_id 必须与会话所有者一致”是跨表规则，由服务层事务检查；
--    - 纠错不直接改知识库，待审 content 不参与回答。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS corrections (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    message_id   bigint      NOT NULL REFERENCES chat_messages (id) ON DELETE CASCADE,
    user_id      bigint      NOT NULL REFERENCES users (id),
    kind         text        NOT NULL CHECK (kind IN ('correction', 'supplement')),
    content      text        NOT NULL CHECK (char_length(btrim(content)) BETWEEN 1 AND 500),
    status       text        NOT NULL DEFAULT 'pending'
                             CHECK (status IN ('pending', 'accepted', 'rejected')),
    handled_by   bigint      REFERENCES users (id),
    handled_at   timestamptz,
    resolution   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_corrections_handled CHECK (
        (status = 'pending'
            AND handled_by IS NULL AND handled_at IS NULL AND resolution IS NULL)
        OR
        (status IN ('accepted', 'rejected')
            AND handled_by IS NOT NULL AND handled_at IS NOT NULL
            AND resolution IS NOT NULL AND char_length(btrim(resolution)) > 0)
    ),
    CONSTRAINT ck_corrections_handled_after CHECK (handled_at IS NULL OR handled_at >= created_at)
);

-- 列表：本人按提交时间倒序；管理端队列：(status, created_at, id)
CREATE INDEX IF NOT EXISTS idx_corrections_user_created
    ON corrections (user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_corrections_queue
    ON corrections (status, created_at, id);

-- ----------------------------------------------------------------------------
-- 2) favorites：收藏（FR-U09）
--    - 唯一键 (user_id, target_type, target_id) 防重复收藏（AC-U09-01）；
--    - 不同类型相同编号可并存（AC-U09-02）；
--    - 多态目标无法建单一外键，目标是否存在/可访问由事务锁行后校验；
--    - 目标永久清理时保留行并写 invalidated_at，接口读时重新校验权限（AC-U09-03）。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS favorites (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         bigint      NOT NULL REFERENCES users (id),
    target_type     text        NOT NULL CHECK (target_type IN ('message', 'document')),
    target_id       bigint      NOT NULL CHECK (target_id > 0),
    invalidated_at  timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_favorites_user_target UNIQUE (user_id, target_type, target_id)
);

CREATE INDEX IF NOT EXISTS idx_favorites_user_created
    ON favorites (user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_favorites_target
    ON favorites (target_type, target_id);

-- ----------------------------------------------------------------------------
-- 3) notifications：站内提醒（FR-U10 新增，本期必须启用）
--    - 纠错办结时检查 users.notify_enabled，再用 (user_id, event_key) 去重生成；
--    - category 与 kind 一致，本期仅 correction_result；
--    - correction_id 创建时必填，纠错记录到期清理时 SET NULL，content 摘要保留；
--    - read_at 空表示未读，首次标记后不覆盖；只能由接收人查询与更新。
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS notifications (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id       bigint       NOT NULL REFERENCES users (id),
    event_key     varchar(128) NOT NULL,
    category      text         NOT NULL CHECK (category IN ('correction_result')),
    kind          text         NOT NULL CHECK (kind IN ('correction_result')),
    content       varchar(300) NOT NULL CHECK (char_length(btrim(content)) BETWEEN 1 AND 300),
    correction_id bigint       REFERENCES corrections (id) ON DELETE SET NULL,
    read_at       timestamptz,
    created_at    timestamptz  NOT NULL DEFAULT now(),
    updated_at    timestamptz  NOT NULL DEFAULT now(),
    CONSTRAINT uq_notifications_user_event UNIQUE (user_id, event_key),
    CONSTRAINT ck_notifications_kind_match CHECK (kind = category),
    CONSTRAINT ck_notifications_read_after CHECK (read_at IS NULL OR read_at >= created_at)
);

-- 注意：不建“correction_result 必须有 correction_id”的 CHECK，
-- 因为纠错到期清理会把 correction_id 置空而保留提醒摘要；创建时必填由服务层校验。

-- 全部列表与未读列表
CREATE INDEX IF NOT EXISTS idx_notifications_user_created
    ON notifications (user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_notifications_user_unread
    ON notifications (user_id, created_at DESC)
    WHERE read_at IS NULL;

-- ============================================================================
-- 复核要点（请梁展榕确认）：
-- 1. updated_at 触发器与命名规范按你的迁移约定统一；
-- 2. corrections.user_id 必须等于 chat_messages 所属会话的 user_id —— 服务层校验，
--    是否加复合外键/触发器由你定；
-- 3. favorites.target_id 的多态清理（删除会话/停用文档时回填 invalidated_at）
--    属于你的清理任务与发布事务；
-- 4. notifications.content 对应接口 summary 字段（脱敏摘要，≤300 字）。
-- ============================================================================
