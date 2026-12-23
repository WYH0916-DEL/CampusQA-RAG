\set ON_ERROR_STOP on

WITH expired AS (
    SELECT id FROM public.login_sessions
    WHERE expires_at <= statement_timestamp()
    ORDER BY expires_at, id
    LIMIT 1000
    FOR UPDATE SKIP LOCKED
), deleted AS (
    DELETE FROM public.login_sessions AS sessions
    USING expired
    WHERE sessions.id = expired.id
    RETURNING 1
)
SELECT count(*) AS deleted_sessions FROM deleted;
