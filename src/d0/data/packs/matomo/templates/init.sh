#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/secrets.sh
. /operations/operations.sh

validate_retention
site_id=${MATOMO_SITE_ID:?Missing Matomo site ID}
case "$site_id" in *[!0-9]*|'') echo 'Matomo site ID must be numeric' >&2; exit 2;; esac
if [ "$site_id" -lt 1 ] || [ "$site_id" -gt 2147483647 ]; then
  echo 'Matomo site ID is outside the supported range' >&2
  exit 2
fi

export MATOMO_ROOT="${MATOMO_ROOT:-/usr/src/matomo}"
export MATOMO_USER_PATH=/matomo-data
export MATOMO_DB_HOST="${D0_SERVICE_MATOMO_DB_HOST:-matomo-db}"
export MATOMO_DB_NAME=matomo
export MATOMO_DB_ADMIN_PASSWORD="$(matomo_db_admin_password)"
export MATOMO_DB_RUNTIME_PASSWORD="$(matomo_db_runtime_password)"
export MATOMO_DB_BACKUP_PASSWORD="$(matomo_db_backup_password)"
export MATOMO_ADMIN_PASSWORD="$(matomo_admin_password)"

attempt=0
until MYSQL_PWD="$MATOMO_DB_ADMIN_PASSWORD" mariadb-admin --host="$MATOMO_DB_HOST" --user=root --silent ping >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 60 ]; then
    echo 'Dedicated MariaDB did not become available' >&2
    exit 1
  fi
  sleep 2
done

core_version=$(php /operations/bootstrap.php version)
version_file=/matomo-data/d0-operations/core-version
php /operations/bootstrap.php database
if [ -f "$version_file" ] && [ "$(cat "$version_file")" != "$core_version" ]; then
  # Protected pre-upgrade collections have a distinct restic tag, so routine
  # backup pruning cannot remove them. Never run component migrations when this
  # online backup or its repository integrity check fails.
  D0_BACKUP_TAG=d0-matomo-pre-upgrade D0_RETENTION_PRUNE=false /operations/backup.sh
fi
# The pinned core bootstrap.php disables enable_browser_archiving_triggering,
# internet downloads, and installer/update paths before the web service starts.
php /operations/bootstrap.php install
printf '%s\n' "$core_version" > "$version_file.tmp"
mv "$version_file.tmp" "$version_file"
printf 'Matomo core schema, credentials, site, privacy, and retention initialized idempotently.\n'
