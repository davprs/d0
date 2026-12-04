#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
: "${RESTORE_SNAPSHOT:?Set RESTORE_SNAPSHOT to an explicit restic snapshot ID}"
: "${RESTORE_POSTGRES_HOST:?Set a fresh isolated PostgreSQL hostname explicitly}"
: "${RESTORE_SENTINEL:?Set the exact operations sentinel expected in the snapshot}"
case "$RESTORE_SNAPSHOT" in *[!A-Za-z0-9_-]*|'') echo 'Invalid snapshot identifier' >&2; exit 2;; esac
case "$RESTORE_SENTINEL" in *[!A-Za-z0-9_-]*|'') echo 'Invalid operations sentinel' >&2; exit 2;; esac
if [ "$RESTORE_POSTGRES_HOST" = "${D0_SERVICE_POSTGRES_HOST:-postgres}" ]; then
  echo 'Restore refuses the live application PostgreSQL host' >&2
  exit 2
fi
. /operations/secrets.sh
export PGPASSWORD="$(postgres_admin_password)"
export RESTIC_PASSWORD="$(restic_password)"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-/repository}"
work="$(mktemp -d /backup/restore.XXXXXX)"
trap 'rm -rf "$work"' EXIT HUP INT TERM
restic restore "$RESTORE_SNAPSHOT" --target "$work" --include '**/app.dump' --include '**/globals.sql'
dump="$(find "$work" -name app.dump -type f | head -n 1)"
globals="$(find "$work" -name globals.sql -type f | head -n 1)"
test -s "$dump" && test -s "$globals"
# Replay globals only into the fresh isolated instance. Its bootstrap postgres role
# already exists; retain the dumped ALTER ROLE while rejecting every other replay error.
replay="$work/globals-replay.sql"
sed '/^CREATE ROLE postgres;$/d' "$globals" > "$replay"
psql -h "$RESTORE_POSTGRES_HOST" -U postgres -d postgres -v ON_ERROR_STOP=1 -f "$replay"
psql -h "$RESTORE_POSTGRES_HOST" -U postgres -d postgres -v ON_ERROR_STOP=1 <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'app_restore' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS app_restore;
CREATE DATABASE app_restore OWNER app_migration;
SQL
pg_restore -h "$RESTORE_POSTGRES_HOST" -U postgres -d app_restore --no-owner --no-privileges --exit-on-error "$dump"
psql -h "$RESTORE_POSTGRES_HOST" -U postgres -d app_restore -v ON_ERROR_STOP=1 <<'SQL'
ALTER SCHEMA app OWNER TO app_migration;
ALTER TABLE app.notes OWNER TO app_migration;
GRANT CONNECT ON DATABASE app_restore TO app_runtime;
GRANT USAGE ON SCHEMA app TO app_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.notes TO app_runtime;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
SQL
rows="$(printf '%s\n' "SELECT count(*) FROM app.notes WHERE title = 'operations-sentinel' AND content = :'sentinel'" | psql -h "$RESTORE_POSTGRES_HOST" -U postgres -d app_restore --set=sentinel="$RESTORE_SENTINEL" -At)"
test "$rows" = 1
printf '%s\n' "SELECT count(*) FROM app.notes WHERE title = 'operations-sentinel' AND content = :'sentinel'" | PGPASSWORD="$(app_runtime_password)" psql -h "$RESTORE_POSTGRES_HOST" -U app_runtime -d app_restore --set=sentinel="$RESTORE_SENTINEL" -At | grep -qx 1
if PGPASSWORD="$(app_runtime_password)" psql -h "$RESTORE_POSTGRES_HOST" -U app_runtime -d app_restore -v ON_ERROR_STOP=1 -c 'CREATE TABLE app.runtime_ddl_denied (id integer)' >/dev/null 2>&1; then
  echo 'Runtime role unexpectedly executed DDL in isolated restore' >&2
  exit 1
fi
printf 'Fresh isolated restore verified exact sentinel and roles. No promotion or public exposure performed.\n'
