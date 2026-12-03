#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
export PGPASSWORD="$POSTGRES_ADMIN_PASSWORD"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-/repository}"
work="$(mktemp -d /backup/collection.XXXXXX)"
trap 'rm -rf "$work"' EXIT HUP INT TERM
# pg_dump is online: no database stop, exclusive lock, or downtime is requested.
pg_dump -h postgres -U postgres -d app --format=custom --file="$work/app.dump"
pg_dumpall -h postgres -U postgres --globals-only --file="$work/globals.sql"
date -u +%Y-%m-%dT%H:%M:%SZ > "$work/collected-at.txt"
if ! restic snapshots --no-lock >/dev/null 2>&1; then
  restic init
fi
restic backup "$work" --host d0-postgres --tag d0-postgres
# Pruning is deliberately unreachable after a failed collection or snapshot.
restic forget --group-by host,tags --keep-daily "${BACKUP_KEEP_DAILY:-30}" --keep-within "${BACKUP_KEEP_WITHIN:-720h}" --prune
restic check
