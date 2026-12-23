#!/bin/sh
set -eu

has_password() {
    case "$1" in
        *[![:space:]]*) return 0 ;;
        *) return 1 ;;
    esac
}

bootstrap_password=${POSTGRES_PASSWORD-}
migration_password=${CAMPUSQA_DB_MIGRATION_PASSWORD-}
runtime_password=${CAMPUSQA_DB_RUNTIME_PASSWORD-}

if ! has_password "$bootstrap_password" || ! has_password "$migration_password" ||
   ! has_password "$runtime_password" || [ "$bootstrap_password" = "$migration_password" ] ||
   [ "$bootstrap_password" = "$runtime_password" ] ||
   [ "$migration_password" = "$runtime_password" ]; then
    printf '%s\n' 'Set three distinct database passwords for bootstrap, migrations and runtime.' >&2
    exit 1
fi

exec docker-entrypoint.sh "$@"
