\set ON_ERROR_STOP on

-- 仅由迁移/维护角色执行：campusqa_app 无 DELETE 权限。
-- 单批最多删除 1000 个到期消息行，级联成对回复与引用快照，续问指针由 FK 自动置 NULL。
BEGIN;

WITH expired AS (
    SELECT id FROM public.chat_messages
    WHERE created_at < statement_timestamp() - interval '365 days'
    ORDER BY created_at, id
    LIMIT 1000
    FOR UPDATE SKIP LOCKED
), deleted AS (
    DELETE FROM public.chat_messages AS messages
    USING expired
    WHERE messages.id = expired.id
    RETURNING 1
)
SELECT count(*) AS deleted_messages FROM deleted;

WITH expired_empty_sessions AS (
    SELECT sessions.id FROM public.chat_sessions AS sessions
    WHERE sessions.updated_at < statement_timestamp() - interval '365 days'
      AND NOT EXISTS (
          SELECT 1 FROM public.chat_messages AS messages
          WHERE messages.session_id = sessions.id
      )
    ORDER BY sessions.updated_at, sessions.id
    LIMIT 1000
    FOR UPDATE OF sessions SKIP LOCKED
), deleted_sessions AS (
    DELETE FROM public.chat_sessions AS sessions
    USING expired_empty_sessions AS expired
    WHERE sessions.id = expired.id
    RETURNING 1
)
SELECT count(*) AS deleted_empty_sessions FROM deleted_sessions;

COMMIT;
