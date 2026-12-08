#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/secrets.sh
. /operations/operations.sh

umask 077
export RESTIC_PASSWORD="$(matomo_restic_password)"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-/repository}"
export RESTIC_CACHE_DIR="${RESTIC_CACHE_DIR:-/tmp/restic-cache}"
host="${D0_SERVICE_MATOMO_DB_HOST:-matomo-db}"
generations=${D0_RETENTION_GENERATIONS:-30}
days=${D0_RETENTION_DAYS:-30}
case "$generations" in *[!0-9]*|'') echo 'Invalid backup generation retention' >&2; exit 2;; esac
case "$days" in *[!0-9]*|'') echo 'Invalid backup age retention' >&2; exit 2;; esac
if [ "$generations" -lt 1 ] || [ "$generations" -gt 10000 ] || \
  [ "$days" -lt 1 ] || [ "$days" -gt 3650 ]; then
  echo 'Backup retention is outside the supported finite bounds' >&2
  exit 2
fi
case "${D0_RETENTION_PRUNE:-true}" in true|false) ;; *) echo 'Invalid backup prune setting' >&2; exit 2;; esac
case "${D0_RETENTION_CHECKS:-true}" in true|false) ;; *) echo 'Invalid backup check setting' >&2; exit 2;; esac
backup_tag=${D0_BACKUP_TAG:-d0-matomo}
case "$backup_tag" in d0-matomo|d0-matomo-pre-upgrade) ;; *) echo 'Invalid fixed backup tag' >&2; exit 2;; esac
work="$(mktemp -d /backup/collection.XXXXXX)"
trap 'rm -rf "$work"' EXIT HUP INT TERM

config=/matomo-data/config/config.ini.php
test -s "$config"
mkdir "$work/config"
cp "$config" "$work/config/config.ini.php"
if [ -f /matomo-data/config/common.ini.php ]; then
  cp /matomo-data/config/common.ini.php "$work/config/common.ini.php"
fi

# A consistent InnoDB online dump needs no database stop, FLUSH TABLES, or write outage.
MYSQL_PWD="$(matomo_db_backup_password)" mariadb-dump \
  --host="$host" --user=matomo_backup --default-character-set=utf8mb4 \
  --single-transaction --quick --skip-lock-tables --triggers --hex-blob \
  --result-file="$work/matomo.sql" matomo
test -s "$work/matomo.sql"
date -u +%Y-%m-%dT%H:%M:%SZ > "$work/collected-at.txt"

if ! restic snapshots --no-lock >/dev/null 2>&1; then
  restic init
fi
# Publication is all-or-nothing for this collection and always precedes pruning/checks.
restic backup "$work" --host d0-matomo --tag "$backup_tag"

if [ "${D0_RETENTION_PRUNE:-true}" = true ]; then
  restic forget --tag "$backup_tag" --group-by host,tags \
    --keep-last "$generations" --keep-within "${days}d" --prune
fi
if [ "${D0_RETENTION_CHECKS:-true}" = true ]; then
  restic check
fi
record_success backup
printf 'Online Matomo database and configuration snapshot published and checked.\n'
