#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/secrets.sh
export PGPASSWORD="$(postgres_admin_password)"
export RESTIC_PASSWORD="$(restic_password)"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-/repository}"
database="${D0_BACKUP_DATABASE:-app}"
case "$database" in *[!A-Za-z0-9_]*|'') echo 'Invalid backup database identifier' >&2; exit 2;; esac
work="$(mktemp -d /backup/collection.XXXXXX)"
trap 'rm -rf "$work"' EXIT HUP INT TERM
# pg_dump is online: no database stop, exclusive lock, or downtime is requested.
pg_dump -h "${D0_SERVICE_POSTGRES_HOST:-postgres}" -U postgres -d "$database" --format=custom --file="$work/app.dump"
pg_dumpall -h "${D0_SERVICE_POSTGRES_HOST:-postgres}" -U postgres --globals-only --file="$work/globals.sql"
date -u +%Y-%m-%dT%H:%M:%SZ > "$work/collected-at.txt"
if ! restic snapshots --no-lock >/dev/null 2>&1; then
  restic init
fi
restic backup "$work" --host d0-postgres --tag d0-postgres
# Collection, publication, or configuration failure exits before destructive pruning.
if [ "${D0_RETENTION_PRUNE:-true}" = "true" ]; then
  restic forget --group-by host,tags \
    --keep-last "${D0_RETENTION_GENERATIONS:-30}" \
    --keep-within "${D0_RETENTION_DAYS:-30}d" \
    --prune
fi
if [ "${D0_RETENTION_CHECKS:-true}" = "true" ]; then
  restic check
fi
