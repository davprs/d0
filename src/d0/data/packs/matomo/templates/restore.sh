#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/secrets.sh

[ "${D0_RESTORE_ISOLATED:-}" = yes ] || {
  echo 'Restore requires D0_RESTORE_ISOLATED=yes and an explicit fresh target' >&2
  exit 2
}
: "${RESTORE_SNAPSHOT:?Set RESTORE_SNAPSHOT to an explicit restic snapshot ID}"
: "${RESTORE_MARIADB_HOST:?Set a fresh isolated MariaDB hostname explicitly}"
: "${RESTORE_MATOMO_DATA:?Set an empty mounted restore data directory explicitly}"
: "${RESTORE_SENTINEL:?Set the exact nonsensitive operations sentinel expected in the snapshot}"
: "${RESTORE_LIVE_SERVER_UUID:?Set the live d0_operations_instance_uuid to prove the target is a different server}"
case "$RESTORE_SNAPSHOT" in *[!A-Za-z0-9_-]*|'') echo 'Invalid snapshot identifier' >&2; exit 2;; esac
case "$RESTORE_SENTINEL" in *[!A-Za-z0-9_-]*|'') echo 'Invalid operations sentinel' >&2; exit 2;; esac
if ! printf '%s\n' "$RESTORE_LIVE_SERVER_UUID" | grep -Eiq '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'; then
  echo 'Restore live-server identity must be a UUID' >&2
  exit 2
fi
case "$RESTORE_MATOMO_DATA" in /restore/[A-Za-z0-9._/-]*) ;; *) echo 'Restore data must be beneath /restore' >&2; exit 2;; esac
case "$RESTORE_MATOMO_DATA" in *..*|*//*|'') echo 'Restore data path is not canonical' >&2; exit 2;; esac
case "$RESTORE_MARIADB_HOST" in *[!A-Za-z0-9.-]*|'') echo 'Restore database host must be a DNS name' >&2; exit 2;; esac
live_host=${D0_SERVICE_MATOMO_DB_HOST:-matomo-db}
if [ "$RESTORE_MARIADB_HOST" = "$live_host" ] || [ "$RESTORE_MARIADB_HOST" = matomo-db ] || \
  [ "$RESTORE_MARIADB_HOST" = localhost ] || [ "$RESTORE_MARIADB_HOST" = 127.0.0.1 ]; then
  echo 'Restore refuses the live Matomo database host' >&2
  exit 2
fi

mounted_at() {
  awk -v path="$1" '$5 == path { found = 1 } END { exit(found ? 0 : 1) }' /proc/self/mountinfo
}
if mounted_at /matomo-data; then
  echo 'Restore refuses a mounted live Matomo data volume' >&2
  exit 2
fi
if ! mounted_at "$RESTORE_MATOMO_DATA"; then
  echo 'Restore data must be a dedicated mounted volume, not container-local storage' >&2
  exit 2
fi
[ -d "$RESTORE_MATOMO_DATA" ] && [ -w "$RESTORE_MATOMO_DATA" ]
if find "$RESTORE_MATOMO_DATA" -mindepth 1 -maxdepth 1 -print -quit | grep -q .; then
  echo 'Restore data directory is not fresh and empty' >&2
  exit 2
fi

# Hostnames are not server identities. Reject a live FQDN, CNAME, container name,
# or network alias before any schema, account, snapshot, or configuration mutation.
# MySQL supports SELECT @@GLOBAL.server_uuid, but pinned MariaDB does not. The
# initialization hook therefore persists an equivalent random instance UUID.
admin_password=$(matomo_db_admin_password)
attempt=0
until MYSQL_PWD="$admin_password" mariadb-admin --host="$RESTORE_MARIADB_HOST" \
  --user=root --silent ping >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 60 ]; then
    echo 'Fresh isolated MariaDB did not become available over the network' >&2
    exit 1
  fi
  sleep 2
done
target_schemas=$(MYSQL_PWD="$admin_password" mariadb \
  --host="$RESTORE_MARIADB_HOST" --user=root --database=mysql \
  --batch --skip-column-names --execute="SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME IN ('matomo', 'matomo_restore')")
target_uuid=
if [ "$(MYSQL_PWD="$admin_password" mariadb \
  --host="$RESTORE_MARIADB_HOST" --user=root --database=mysql \
  --batch --skip-column-names --execute="SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = 'matomo'")" = 1 ]; then
  target_uuid=$(MYSQL_PWD="$admin_password" mariadb \
    --host="$RESTORE_MARIADB_HOST" --user=root --database=mysql \
    --batch --skip-column-names --execute="SELECT option_value FROM matomo.matomo_option WHERE option_name = 'd0_operations_instance_uuid'")
fi
if [ -n "$target_uuid" ] && [ "$(printf '%s' "$target_uuid" | tr 'A-F' 'a-f')" = \
  "$(printf '%s' "$RESTORE_LIVE_SERVER_UUID" | tr 'A-F' 'a-f')" ]; then
  echo 'Restore target is the live MariaDB server despite its different hostname' >&2
  exit 2
fi
if [ "$target_schemas" != 0 ]; then
  echo 'Restore target contains an existing Matomo schema; a fresh server is required' >&2
  exit 2
fi

umask 077
export RESTIC_PASSWORD="$(matomo_restic_password)"
export RESTIC_REPOSITORY="${RESTIC_REPOSITORY:-/repository}"
export RESTIC_CACHE_DIR="${RESTIC_CACHE_DIR:-/tmp/restic-cache}"
work="$(mktemp -d /backup/restore.XXXXXX)"
trap 'rm -rf "$work"' EXIT HUP INT TERM
restic restore "$RESTORE_SNAPSHOT" --no-lock --target "$work" \
  --include '**/matomo.sql' --include '**/config/*.php' --include '**/collected-at.txt'
dump="$(find "$work" -type f -name matomo.sql -print)"
config="$(find "$work" -type f -path '*/config/config.ini.php' -print)"
[ "$(printf '%s\n' "$dump" | sed '/^$/d' | wc -l)" -eq 1 ]
[ "$(printf '%s\n' "$config" | sed '/^$/d' | wc -l)" -eq 1 ]
test -s "$dump" && test -s "$config"
mkdir "$RESTORE_MATOMO_DATA/config"
cp -a "$(dirname "$config")/." "$RESTORE_MATOMO_DATA/config/"

export MATOMO_ROOT="${MATOMO_ROOT:-/usr/src/matomo}"
export MATOMO_USER_PATH="$RESTORE_MATOMO_DATA"
export MATOMO_DB_HOST="$RESTORE_MARIADB_HOST"
export MATOMO_DB_NAME=matomo_restore
export MATOMO_DB_ADMIN_PASSWORD="$(matomo_db_admin_password)"
export MATOMO_DB_RUNTIME_PASSWORD="$(matomo_db_runtime_password)"
export MATOMO_DB_BACKUP_PASSWORD="$(matomo_db_backup_password)"
php /operations/bootstrap.php database-restore
MYSQL_PWD="$MATOMO_DB_ADMIN_PASSWORD" mariadb \
  --host="$RESTORE_MARIADB_HOST" --user=root --default-character-set=utf8mb4 \
  matomo_restore < "$dump"

# Core configuration disables emails_enabled, enable_internet_features,
# enable_browser_archiving_triggering, tracking, reports, and outbound plugins.
php /operations/bootstrap.php suppress-restore
php /operations/bootstrap.php verify-restore
rows="$(MYSQL_PWD="$MATOMO_DB_RUNTIME_PASSWORD" mariadb \
  --host="$RESTORE_MARIADB_HOST" --user=matomo_runtime --database=matomo_restore \
  --batch --skip-column-names --execute="SELECT COUNT(*) FROM matomo_option WHERE option_name = 'd0_operations_sentinel' AND option_value = '$RESTORE_SENTINEL'")"
[ "$rows" = 1 ]
reports="$(MYSQL_PWD="$MATOMO_DB_RUNTIME_PASSWORD" mariadb \
  --host="$RESTORE_MARIADB_HOST" --user=matomo_runtime --database=matomo_restore \
  --batch --skip-column-names --execute='SELECT COUNT(*) FROM matomo_report WHERE deleted = 0')"
[ "$reports" = 0 ]
printf 'Fresh isolated restore verified the exact sentinel and outbound suppression. No promotion, service start, or live-volume write performed.\n'
