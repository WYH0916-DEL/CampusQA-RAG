\set ON_ERROR_STOP on

WITH expired AS (
    SELECT id FROM public.operation_keys
    WHERE expires_at <= statement_timestamp()
    ORDER BY expires_at, id
    LIMIT 1000
    FOR UPDATE SKIP LOCKED
), deleted AS (
    DELETE FROM public.operation_keys AS keys
    USING expired
    WHERE keys.id = expired.id
    RETURNING 1
)
SELECT count(*) AS deleted_operation_keys FROM deleted;
