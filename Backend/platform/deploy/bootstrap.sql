\set ON_ERROR_STOP on
\set bootstrap_password ''
\set migration_password ''
\set runtime_password ''
\getenv bootstrap_password POSTGRES_PASSWORD
\getenv migration_password CAMPUSQA_DB_MIGRATION_PASSWORD
\getenv runtime_password CAMPUSQA_DB_RUNTIME_PASSWORD

BEGIN;

SET LOCAL log_statement TO 'none';
SET LOCAL log_min_duration_statement TO -1;
SET LOCAL log_min_error_statement TO 'panic';

SELECT pg_catalog.current_database() AS database_name,
       :'bootstrap_password' ~ '[^[:space:]]'
       AND :'migration_password' ~ '[^[:space:]]'
       AND :'runtime_password' ~ '[^[:space:]]'
       AND :'bootstrap_password' <> :'migration_password'
       AND :'bootstrap_password' <> :'runtime_password'
       AND :'migration_password' <> :'runtime_password' AS passwords_valid
\gset
\unset bootstrap_password

\if :passwords_valid
\else
DO $$ BEGIN
    RAISE EXCEPTION 'Set three distinct database passwords for bootstrap, migrations and runtime';
END; $$;
\endif

SET LOCAL password_encryption TO 'scram-sha-256';
CREATE ROLE campusqa_migrate LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
    NOREPLICATION NOBYPASSRLS PASSWORD :'migration_password';
CREATE ROLE campusqa_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
    NOREPLICATION NOBYPASSRLS PASSWORD :'runtime_password';
\unset migration_password
\unset runtime_password

REVOKE ALL ON DATABASE :"database_name" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"database_name" TO campusqa_migrate, campusqa_app;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO campusqa_migrate;
GRANT USAGE ON SCHEMA public TO campusqa_app;

ALTER DATABASE :"database_name" SET timezone = 'Asia/Shanghai';
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

COMMIT;
