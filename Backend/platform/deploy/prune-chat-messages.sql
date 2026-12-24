\set ON_ERROR_STOP on

-- 仅由迁移/维护角色执行：campusqa_app 无 DELETE 权限。
-- 按整轮问答对清理：仅当用户提问与其助手回复均满 365 天时才删除用户行（FK 级联回复与引用快照），
-- 避免提问刚超期而回复未到期时被级联误删；续问指针由 FK 自动置 NULL。
-- 单批最多选 1,000 个到期的用户提问行（每行对应唯一一轮回复），deleted_turns 返回本轮删除的提问行数。
BEGIN;

WITH expired AS (
    SELECT u.id
    FROM public.chat_messages AS u
    JOIN public.chat_messages AS a
      ON a.reply_to = u.id AND a.session_id = u.session_id
    WHERE u.role = 'user'
      AND u.created_at < statement_timestamp() - interval '365 days'
      AND a.created_at < statement_timestamp() - interval '365 days'
    ORDER BY u.created_at, u.id
    LIMIT 1000
    FOR UPDATE OF u SKIP LOCKED
), deleted AS (
    DELETE FROM public.chat_messages AS messages
    USING expired
    WHERE messages.id = expired.id
    RETURNING 1
)
SELECT count(*) AS deleted_turns FROM deleted;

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
