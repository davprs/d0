#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
: "${RESTORE_SNAPSHOT:?Set RESTORE_SNAPSHOT to an explicit restic snapshot ID}"
case "$RESTORE_SNAPSHOT" in *[!A-Za-z0-9_-]*|'') echo 'Invalid snapshot identifier' >&2; exit 2;; esac
export PGPASSWORD="$POSTGRES_ADMIN_PASSWORD"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-/repository}"
work="$(mktemp -d /backup/restore.XXXXXX)"
trap 'rm -rf "$work"' EXIT HUP INT TERM
restic restore "$RESTORE_SNAPSHOT" --target "$work" --include '**/app.dump' --include '**/globals.sql'
dump="$(find "$work" -name app.dump -type f | head -n 1)"
globals="$(find "$work" -name globals.sql -type f | head -n 1)"
test -s "$dump" && test -s "$globals"
# Globals are verified but never applied to this shared PostgreSQL instance.
psql -h postgres -U postgres -d postgres -v ON_ERROR_STOP=1 <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'app_restore' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS app_restore;
CREATE DATABASE app_restore OWNER app_migration;
SQL
pg_restore -h postgres -U postgres -d app_restore --no-owner --no-privileges --exit-on-error "$dump"
rows="$(psql -h postgres -U postgres -d app_restore -Atc 'SELECT count(*) FROM app.notes')"
printf 'Isolated restore verified in app_restore (%s notes). No promotion or globals replay performed.\n' "$rows"
