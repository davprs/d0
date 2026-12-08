#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
compose="docker compose -f compose.yaml"
temporary_root=${D0_ACCEPTANCE_TMPDIR:-${TMPDIR:-$PWD/.runtime}}
mkdir -p "$temporary_root"
work=$(mktemp -d "$temporary_root/d0-matomo-operations.XXXXXX")
project=$($compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
operations_image=$($compose --profile operations config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["matomo-backup"]["image"])')
database_image=$($compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["matomo-db"]["image"])')
run_id=$(cat /proc/sys/kernel/random/uuid | tr -d '-')
repository=/repository/d0-operations-${run_id}
pre_upgrade_repository=${repository}-pre-upgrade
restore_name="d0-matomo-restore-${run_id}"
archive_container="d0-matomo-archive-${run_id}"
restore_db_volume="${restore_name}-db"
restore_data_volume="${restore_name}-data"
restore_network="${restore_name}-network"
sentinel=$(cat /proc/sys/kernel/random/uuid)
visitor=$(cat /proc/sys/kernel/random/uuid | tr -d '-' | cut -c1-16)
visit=
remote_work_created=0
minikube_local() {
  env -u DOCKER_HOST -u DOCKER_TLS_VERIFY -u DOCKER_CERT_PATH minikube "$@"
}
operation_file_exists() {
  if [ "$remote_work_created" = 1 ]; then
    minikube_local ssh "sudo test -e '$work/$1'" >/dev/null
  else
    [ -e "$work/$1" ]
  fi
}
operation_file_remove() {
  if [ "$remote_work_created" = 1 ]; then
    minikube_local ssh "sudo rm -f -- '$work/$1'" >/dev/null
  else
    rm -f -- "$work/$1"
  fi
}
operation_file_mode() {
  if [ "$remote_work_created" = 1 ]; then
    # Minikube's SSH transport can terminate stdout with CR rather than LF.
    minikube_local ssh "sudo stat -c '%a' '$work/$1'" | tr -d '\r'
  else
    stat -c '%a' "$work/$1"
  fi
}

db_admin() {
  $compose exec -T matomo-db sh -c \
    'MYSQL_PWD="$(cat "$D0_SECRET_MATOMO_DB_ADMIN_FILE")" exec mariadb --user=root --default-character-set=utf8mb4 --batch --skip-column-names --database=matomo --execute="$1"' \
    sh "$1"
}
restore_admin() {
  docker exec -i "$restore_name" sh -c \
    'MYSQL_PWD="$(cat /run/secrets/admin)" exec mariadb --user=root --default-character-set=utf8mb4 --batch --skip-column-names --database=mysql --execute="$1"' \
    sh "$1"
}
restic_run() {
  repository=$1
  shift
  $compose --profile operations run --rm --no-deps --entrypoint sh \
    -e D0_TEST_REPOSITORY="$repository" matomo-backup \
    -c '. /operations/secrets.sh; export RESTIC_PASSWORD="$(matomo_restic_password)"; export RESTIC_REPOSITORY="$D0_TEST_REPOSITORY"; exec restic "$@"' \
    sh "$@"
}
restic_json() {
  restic_run "$1" snapshots --no-lock --json
}
snapshots() {
  restic_json "$repository" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'
}
latest_snapshot() {
  restic_json "$repository" | python3 -c 'import json,sys; print(max(json.load(sys.stdin), key=lambda snapshot: snapshot["time"])["short_id"])'
}
live_fingerprint() {
  if restic_json /repository >"$work/live-snapshots.json" 2>/dev/null; then
    sha256sum "$work/live-snapshots.json" | cut -d ' ' -f 1
  else
    printf 'unavailable\n'
  fi
}
restore_run() {
  docker run --rm --network "${RESTORE_NETWORK:-$restore_network}" --user 33:33 --read-only \
    --cap-drop ALL --security-opt no-new-privileges:true \
    --tmpfs /tmp:rw,noexec,nosuid,size=64m \
    --volume "${project}_matomo-backups:/repository:ro" \
    --volume "$restore_data_volume:/restore/data" \
    --volume "$work/restore-scratch:/backup" \
    --mount "type=bind,src=$PWD/.runtime/secrets/matomo-db-admin,dst=/run/secrets/matomo-db-admin/credentials,readonly" \
    --mount "type=bind,src=$PWD/.runtime/secrets/matomo-db-runtime,dst=/run/secrets/matomo-db-runtime/credentials,readonly" \
    --mount "type=bind,src=$PWD/.runtime/secrets/matomo-db-backup,dst=/run/secrets/matomo-db-backup/credentials,readonly" \
    --mount "type=bind,src=$PWD/.runtime/secrets/matomo-restic-repository,dst=/run/secrets/matomo-restic-repository/credentials,readonly" \
    -e D0_SECRET_MATOMO_DB_ADMIN_FILE=/run/secrets/matomo-db-admin/credentials \
    -e D0_SECRET_MATOMO_DB_RUNTIME_FILE=/run/secrets/matomo-db-runtime/credentials \
    -e D0_SECRET_MATOMO_DB_BACKUP_FILE=/run/secrets/matomo-db-backup/credentials \
    -e D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE=/run/secrets/matomo-restic-repository/credentials \
    -e D0_SERVICE_MATOMO_DB_HOST=matomo-db \
    -e D0_RESTORE_ISOLATED="${D0_RESTORE_ISOLATED:-}" \
    -e RESTIC_REPOSITORY="$repository" \
    -e RESTORE_SNAPSHOT="$snapshot" \
    -e RESTORE_MARIADB_HOST="${RESTORE_MARIADB_HOST:-$restore_name}" \
    -e RESTORE_LIVE_SERVER_UUID="${RESTORE_LIVE_SERVER_UUID:-$live_server_uuid}" \
    -e RESTORE_MATOMO_DATA=/restore/data \
    -e RESTORE_SENTINEL="$sentinel" \
    "$operations_image" /operations/restore.sh
}
cleanup() {
  original_status=$?
  trap - EXIT HUP INT TERM
  cleanup_status=0
  if docker ps -a --format '{{ "{{.Names}}" }}' >"$work/restore-containers"; then
    if grep -Fxq "$restore_name" "$work/restore-containers"; then
      docker rm -f "$restore_name" >/dev/null || cleanup_status=1
    fi
    if grep -Fxq "$archive_container" "$work/restore-containers"; then
      docker rm -f "$archive_container" >/dev/null || cleanup_status=1
    fi
  else
    cleanup_status=1
  fi
  if docker network ls --format '{{ "{{.Name}}" }}' >"$work/networks"; then
    if grep -Fxq "$restore_network" "$work/networks" && ! docker network rm "$restore_network" >/dev/null; then
      cleanup_status=1
    fi
  else
    cleanup_status=1
  fi
  for volume in "$restore_db_volume" "$restore_data_volume"; do
    if docker volume ls --format '{{ "{{.Name}}" }}' >"$work/volumes"; then
      if grep -Fxq "$volume" "$work/volumes" && ! docker volume rm "$volume" >/dev/null; then
        cleanup_status=1
      fi
    else
      cleanup_status=1
    fi
  done
  if ! $compose exec -T matomo-db sh -c \
    'MYSQL_PWD="$(cat "$D0_SECRET_MATOMO_DB_ADMIN_FILE")" exec mariadb --user=root --database=matomo --execute="DELETE FROM matomo_option WHERE option_name = '\''d0_operations_sentinel'\''"'; then
    echo 'Owned Matomo operations sentinel cleanup failed' >&2
    cleanup_status=1
  fi
  if ! $compose --profile operations run --rm --no-deps --entrypoint sh \
    -e D0_TEST_REPOSITORY="$repository" matomo-backup \
    -c 'rm -rf -- "$D0_TEST_REPOSITORY" "$D0_TEST_REPOSITORY-pre-upgrade" && test ! -e "$D0_TEST_REPOSITORY" && test ! -e "$D0_TEST_REPOSITORY-pre-upgrade"'; then
    echo 'Owned private Matomo restic repository cleanup failed' >&2
    cleanup_status=1
  fi
  if docker ps -a --format '{{ "{{.Names}}" }}' | grep -Fxq "$restore_name"; then
    echo 'Owned isolated Matomo restore database remains after cleanup' >&2
    cleanup_status=1
  fi
  if docker ps -a --format '{{ "{{.Names}}" }}' | grep -Fxq "$archive_container"; then
    echo 'Owned forced-kill Matomo archive container remains after cleanup' >&2
    cleanup_status=1
  fi
  for volume in "$restore_db_volume" "$restore_data_volume"; do
    if docker volume ls --format '{{ "{{.Name}}" }}' | grep -Fxq "$volume"; then
      echo "Owned isolated restore volume remains after cleanup: $volume" >&2
      cleanup_status=1
    fi
  done
  if docker network ls --format '{{ "{{.Name}}" }}' | grep -Fxq "$restore_network"; then
    echo 'Owned isolated restore network remains after cleanup' >&2
    cleanup_status=1
  fi
  if [ "$remote_work_created" = 1 ]; then
    if ! minikube_local ssh "sudo rm -rf -- '$work' && test ! -e '$work'" >/dev/null; then
      echo 'Owned remote Matomo operations temporary-directory cleanup failed' >&2
      cleanup_status=1
    fi
  fi
  if ! rm -rf "$work" || [ -e "$work" ]; then
    echo 'Owned Matomo operations temporary-directory cleanup failed' >&2
    cleanup_status=1
  fi
  if [ "$original_status" -ne 0 ]; then
    exit "$original_status"
  fi
  exit "$cleanup_status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir "$work/rights" "$work/control" "$work/bin" "$work/restore-scratch"
chmod 0777 "$work/rights" "$work/control" "$work/restore-scratch"
cat >"$work/bin/mariadb-dump" <<'SH'
#!/bin/sh
set -eu
: > /test-control/dump-started
/usr/bin/mariadb-dump "$@" &
dump_pid=$!
trap 'kill "$dump_pid" 2>/dev/null || true' HUP INT TERM
# Keep the real online collection running while the test issues live queries.
sleep 5
wait "$dump_pid"
SH
cat >"$work/bin/php" <<'SH'
#!/bin/sh
set -eu
: > /test-control/archive-started
/usr/local/bin/php "$@" &
php_pid=$!
trap 'kill "$php_pid" 2>/dev/null || true' HUP INT TERM
sleep 5
wait "$php_pid"
SH
chmod 0555 "$work/bin/mariadb-dump" "$work/bin/php"
if [ "${D0_COMPOSE_MINIKUBE_STAGE:-0}" = 1 ]; then
  case "$work" in *[!A-Za-z0-9_./-]*|'') echo 'Unsafe remote Matomo operations staging path' >&2; exit 2;; esac
  # A remote Docker daemon resolves these test-only bind mounts inside Minikube,
  # not on the host running this script. Stage every container-written path and
  # use the remote-aware helpers above for markers and rights-file assertions.
  minikube_local ssh "sudo mkdir -p -- '$work/bin' '$work/control' '$work/rights' '$work/restore-scratch' && sudo chown -R docker:docker -- '$work' && sudo chmod 0777 '$work/control' '$work/rights' '$work/restore-scratch'" >/dev/null
  remote_work_created=1
  for wrapper in mariadb-dump php; do
    minikube_local cp "$work/bin/$wrapper" "$work/bin/$wrapper" >/dev/null
  done
  minikube_local ssh "sudo chmod 0555 '$work/bin/mariadb-dump' '$work/bin/php'" >/dev/null
fi

live_before=$(live_fingerprint)
live_server_uuid=$(db_admin "SELECT option_value FROM matomo_option WHERE option_name = 'd0_operations_instance_uuid'")
printf '%s\n' "$live_server_uuid" | grep -Eiq '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
live_database_container=$(docker ps \
  --filter "label=com.docker.compose.project=$project" \
  --filter "label=com.docker.compose.service=matomo-db" \
  --format '{{ "{{.Names}}" }}')
[ -n "$live_database_container" ]
[ "$(printf '%s\n' "$live_database_container" | wc -l)" -eq 1 ]
live_config_before=$($compose exec -T matomo sha256sum /var/www/html/config/config.ini.php | cut -d ' ' -f 1)

# Exercise the real archive and finite-retention jobs and their bounded telemetry.
track_visit() {
  $compose exec -T matomo curl --fail --silent --show-error --output /dev/null --get \
    --data 'idsite=1' --data 'rec=1' --data 'action_name=d0-operations' \
    --data-urlencode "url=http://example.invalid/d0-operations/$run_id" \
    --data "_id=$visitor" http://127.0.0.1:8080/matomo.php
}
$compose --profile operations run --rm --no-deps matomo-archive >/dev/null
track_visit
expired_visit=$(db_admin "SELECT idvisit FROM matomo_log_visit WHERE idsite = 1 AND HEX(idvisitor) = UPPER('$visitor') ORDER BY idvisit DESC LIMIT 1")
case "$expired_visit" in *[!0-9]*|'') echo 'Real tracker did not create an expired-data fixture' >&2; exit 1;; esac
db_admin "UPDATE matomo_log_visit SET visit_first_action_time = UTC_TIMESTAMP() - INTERVAL 365 DAY, visit_last_action_time = UTC_TIMESTAMP() - INTERVAL 365 DAY WHERE idvisit = $expired_visit"
$compose --profile operations run --rm --no-deps matomo-retention >/dev/null
[ "$(db_admin "SELECT COUNT(*) FROM matomo_log_visit WHERE idvisit = $expired_visit")" = 0 ] || {
  echo 'Real Matomo retention did not delete the expired raw visit' >&2
  exit 1
}
archive_month=$(db_admin "SELECT DATE_FORMAT(UTC_TIMESTAMP(), '%Y_%m')")
case "$archive_month" in *[!0-9_]*|'') echo 'Could not determine the current Matomo archive schema' >&2; exit 1;; esac
# Exercise the pinned ReportsPurger with rows in both real archive table types.
# 1900 is older than even the maximum supported 1200-month retention setting.
db_admin "CREATE TABLE IF NOT EXISTS matomo_archive_numeric_1900_01 LIKE matomo_archive_numeric_$archive_month; CREATE TABLE IF NOT EXISTS matomo_archive_blob_1900_01 LIKE matomo_archive_blob_$archive_month; DELETE FROM matomo_archive_numeric_1900_01 WHERE name = 'd0_expired_report'; DELETE FROM matomo_archive_blob_1900_01 WHERE name = 'd0_expired_report'; INSERT INTO matomo_archive_numeric_1900_01 (idarchive, name, idsite, date1, date2, period, ts_archived, value) VALUES (1, 'd0_expired_report', 1, '1900-01-01', '1900-01-01', 1, '1900-01-02 00:00:00', 1); INSERT INTO matomo_archive_blob_1900_01 (idarchive, name, idsite, date1, date2, period, ts_archived, value) VALUES (1, 'd0_expired_report', 1, '1900-01-01', '1900-01-01', 1, '1900-01-02 00:00:00', 'expired-report')"
[ "$(db_admin "SELECT COUNT(*) FROM matomo_archive_numeric_1900_01 WHERE name = 'd0_expired_report'")" = 1 ]
[ "$(db_admin "SELECT COUNT(*) FROM matomo_archive_blob_1900_01 WHERE name = 'd0_expired_report'")" = 1 ]
$compose --profile operations run --rm --no-deps matomo-retention >/dev/null
for archive_type in numeric blob; do
  [ "$(db_admin "SELECT COUNT(*) FROM matomo_archive_${archive_type}_1900_01 WHERE name = 'd0_expired_report'")" = 0 ] || {
    echo "Real Matomo retention did not purge the expired $archive_type report" >&2
    exit 1
  }
done
[ "$(db_admin "SELECT option_value FROM matomo_option WHERE option_name = 'delete_logs_older_than'")" = 180 ]
[ "$(db_admin "SELECT option_value FROM matomo_option WHERE option_name = 'delete_reports_older_than'")" = 24 ]
metrics=$($compose exec -T matomo curl --fail --silent --show-error http://127.0.0.1:8080/d0-metrics.php)
for operation in archive retention; do
  printf '%s\n' "$metrics" | grep -Eq "^d0_matomo_operation_last_success_timestamp_seconds\\{operation=\"${operation}\"\\} [0-9]{1,10}$"
done
$compose exec -T matomo curl --fail --silent --show-error http://127.0.0.1:8080/d0-health.php | grep -qx ok

# The shared archive lock, not just CronJob Forbid, rejects a concurrent external run.
$compose --profile operations run --rm --no-deps \
  --volume "$work/bin:/test-bin:ro" --volume "$work/control:/test-control" \
  -e PATH="/test-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  matomo-archive >"$work/first-archive.log" 2>&1 &
archive_pid=$!
attempts=0
until operation_file_exists control/archive-started; do
  attempts=$((attempts + 1))
  if [ "$attempts" -ge 60 ] || ! kill -0 "$archive_pid" 2>/dev/null; then
    wait "$archive_pid"
    echo 'First archive did not reach its real core operation' >&2
    exit 1
  fi
  sleep 1
done
if $compose --profile operations run --rm --no-deps matomo-archive >"$work/concurrent-archive.log" 2>&1; then
  echo 'Concurrent Matomo archive unexpectedly succeeded' >&2
  exit 1
fi
grep -q 'refusing concurrent archiving' "$work/concurrent-archive.log"
wait "$archive_pid"

# Force-kill an owned archiver after it enters core. The next real run must
# reacquire the kernel-released lock without deleting its retained lock file.
operation_file_remove control/archive-started
$compose --profile operations run --rm --no-deps --name "$archive_container" \
  --volume "$work/bin:/test-bin:ro" --volume "$work/control:/test-control" \
  -e PATH="/test-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  matomo-archive >"$work/killed-archive.log" 2>&1 &
archive_pid=$!
attempts=0
until operation_file_exists control/archive-started; do
  attempts=$((attempts + 1))
  if [ "$attempts" -ge 60 ] || ! kill -0 "$archive_pid" 2>/dev/null; then
    wait "$archive_pid"
    echo 'Owned archive did not reach core before the forced-kill drill' >&2
    exit 1
  fi
  sleep 1
done
docker kill --signal KILL "$archive_container" >/dev/null
if wait "$archive_pid"; then
  echo 'Force-killed Matomo archive unexpectedly succeeded' >&2
  exit 1
fi
$compose --profile operations run --rm --no-deps matomo-archive >/dev/null

# Create one nonsynthetic-marker-free, nonsensitive visit through the real tracker.
track_visit
visit=$(db_admin "SELECT idvisit FROM matomo_log_visit WHERE idsite = 1 AND HEX(idvisitor) = UPPER('$visitor') ORDER BY idvisit DESC LIMIT 1")
case "$visit" in *[!0-9]*|'') echo 'Real tracker did not create a numeric visit descriptor' >&2; exit 1;; esac

# PrivacyManager rights export writes only to an explicit new file; no rows are logged.
$compose --profile operations run --rm --no-deps \
  --volume "$work/rights:/rights" matomo-backup \
  /operations/rights.sh export --site 1 --visit "$visit" --output /rights/export.json >"$work/rights-export.log" 2>&1
[ "$(operation_file_mode rights/export.json)" = 600 ]
$compose --profile operations run --rm --no-deps --entrypoint php \
  --volume "$work/rights:/rights:ro" -e D0_TEST_VISIT="$visit" matomo-backup \
  -r '$payload = json_decode(file_get_contents("/rights/export.json"), true, 512, JSON_THROW_ON_ERROR); $found = false; foreach ($payload as $rows) { foreach ($rows as $row) { if ((string) ($row["idvisit"] ?? "") === getenv("D0_TEST_VISIT")) { $found = true; } } } exit($found ? 0 : 1);'
if $compose --profile operations run --rm --no-deps \
  --volume "$work/rights:/rights" matomo-backup \
  /operations/rights.sh export --site '1;SELECT' --visit "$visit" --output /rights/invalid.json >/dev/null 2>&1; then
  echo 'Rights export unexpectedly accepted a nonnumeric site identifier' >&2
  exit 1
fi
! operation_file_exists rights/invalid.json
$compose --profile operations run --rm --no-deps matomo-backup \
  /operations/rights.sh delete --site 1 --visit "$visit" >/dev/null
[ "$(db_admin "SELECT COUNT(*) FROM matomo_log_visit WHERE idvisit = $visit")" = 0 ]

# The exact restore sentinel is private test state and is removed during cleanup.
db_admin "INSERT INTO matomo_option (option_name, option_value, autoload) VALUES ('d0_operations_sentinel', '$sentinel', 0)"

# Force the retained-version upgrade branch. A missing repository credential must
# stop before initialization; the valid retry must publish a separately tagged
# pre-upgrade snapshot and advance the marker only after successful completion.
$compose exec -T matomo sh -c \
  "printf '0.0.0-test\n' > /var/www/html/d0-operations/core-version"
if $compose run --rm --no-deps \
  -e RESTIC_REPOSITORY="$pre_upgrade_repository" \
  -e D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE=/run/secrets/missing \
  matomo-init >"$work/pre-upgrade-failure.log" 2>&1; then
  echo 'Matomo initialization unexpectedly migrated without a readable backup credential' >&2
  exit 1
fi
[ "$($compose exec -T matomo cat /var/www/html/d0-operations/core-version)" = 0.0.0-test ]
$compose run --rm --no-deps -e RESTIC_REPOSITORY="$pre_upgrade_repository" \
  matomo-init >"$work/pre-upgrade-success.log" 2>&1
[ "$($compose exec -T matomo cat /var/www/html/d0-operations/core-version)" != 0.0.0-test ]
restic_json "$pre_upgrade_repository" | python3 -c \
  'import json,sys; snapshots=json.load(sys.stdin); assert snapshots and all("d0-matomo-pre-upgrade" in snapshot.get("tags", []) for snapshot in snapshots)'

# A real dump child and its backup remain active while live DB, web, and tracking
# queries succeed concurrently. No database stop or table lock is introduced.
$compose --profile operations run --rm --no-deps \
  --volume "$work/bin:/test-bin:ro" --volume "$work/control:/test-control" \
  -e PATH="/test-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  -e RESTIC_REPOSITORY="$repository" matomo-backup >"$work/online-backup.log" 2>&1 &
backup_pid=$!
attempts=0
until operation_file_exists control/dump-started; do
  attempts=$((attempts + 1))
  if [ "$attempts" -ge 120 ] || ! kill -0 "$backup_pid" 2>/dev/null; then
    wait "$backup_pid"
    echo 'Online backup did not reach its real database collection' >&2
    exit 1
  fi
  sleep 1
done
kill -0 "$backup_pid" 2>/dev/null
[ "$(db_admin 'SELECT 1')" = 1 ]
$compose exec -T matomo curl --fail --silent --show-error http://127.0.0.1:8080/d0-health.php | grep -qx ok
track_visit
wait "$backup_pid"
# This immediately catches a read-only operational-state mount regression.
metrics=$($compose exec -T matomo curl --fail --silent --show-error http://127.0.0.1:8080/d0-metrics.php)
printf '%s\n' "$metrics" | grep -Eq '^d0_matomo_operation_last_success_timestamp_seconds\{operation="backup"\} [0-9]{1,10}$'
snapshot=$(latest_snapshot)

# Failed collection, repository authentication, and configuration never publish.
before=$(snapshots)
if $compose --profile operations run --rm --no-deps \
  -e RESTIC_REPOSITORY="$repository" -e MATOMO_DB_BACKUP_PASSWORD=definitely-wrong \
  matomo-backup >"$work/wrong-db.log" 2>&1; then
  echo 'Matomo backup unexpectedly succeeded with invalid database credentials' >&2
  exit 1
fi
[ "$before" = "$(snapshots)" ]
if $compose --profile operations run --rm --no-deps \
  -e RESTIC_REPOSITORY="$repository" -e RESTIC_PASSWORD=definitely-wrong \
  matomo-backup >"$work/wrong-restic.log" 2>&1; then
  echo 'Matomo backup unexpectedly succeeded with invalid restic credentials' >&2
  exit 1
fi
[ "$before" = "$(snapshots)" ]
if $compose --profile operations run --rm --no-deps \
  -e RESTIC_REPOSITORY="$repository" -e D0_RETENTION_GENERATIONS=invalid \
  matomo-backup >"$work/invalid-retention.log" 2>&1; then
  echo 'Matomo backup unexpectedly accepted invalid retention configuration' >&2
  exit 1
fi
[ "$before" = "$(snapshots)" ]

# Start a fresh unexposed database on an internal restore-only network with no
# route to the live application database, plus separately owned empty volumes.
docker network create --internal "$restore_network" >/dev/null
docker volume create "$restore_db_volume" >/dev/null
docker volume create "$restore_data_volume" >/dev/null
docker run --rm --user 0:0 --volume "$restore_data_volume:/restore/data" \
  --entrypoint sh "$operations_image" -c 'chown 33:33 /restore/data'
docker run -d --name "$restore_name" --network "$restore_network" \
  --user 999:999 --volume "$restore_db_volume:/var/lib/mysql" \
  --mount "type=bind,src=$PWD/.runtime/secrets/matomo-db-admin,dst=/run/secrets/admin,readonly" \
  -e MARIADB_ROOT_PASSWORD_FILE=/run/secrets/admin "$database_image" >/dev/null
attempts=0
until docker exec "$restore_name" mariadb-admin --protocol=socket --user=root \
  --password="$(cat "$PWD/.runtime/secrets/matomo-db-admin")" --silent ping >/dev/null 2>&1; do
  attempts=$((attempts + 1))
  if [ "$attempts" -ge 120 ]; then
    echo 'Fresh isolated MariaDB did not become available' >&2
    exit 1
  fi
  sleep 1
done

# Missing isolation, live-host, and live-volume attempts fail before collection.
if docker run --rm --network "${project}_backend" --user 33:33 \
  --volume "$restore_data_volume:/restore/data" "$operations_image" \
  /operations/restore.sh >/dev/null 2>&1; then
  echo 'Restore unexpectedly ran without D0_RESTORE_ISOLATED' >&2
  exit 1
fi
if D0_RESTORE_ISOLATED=yes RESTORE_MARIADB_HOST=matomo-db restore_run >/dev/null 2>&1; then
  echo 'Restore unexpectedly accepted the live database host' >&2
  exit 1
fi
if RESTORE_NETWORK="${project}_backend" D0_RESTORE_ISOLATED=yes \
  RESTORE_MARIADB_HOST="$live_database_container" restore_run >"$work/live-alias.log" 2>&1; then
  echo 'Restore unexpectedly accepted an alternate live database DNS name' >&2
  exit 1
fi
grep -q 'target is the live MariaDB server' "$work/live-alias.log"
[ "$(db_admin "SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = 'matomo_restore'")" = 0 ]
if $compose --profile operations run --rm --no-deps \
  -e D0_RESTORE_ISOLATED=yes -e RESTORE_SNAPSHOT="$snapshot" \
  -e RESTORE_MARIADB_HOST="$restore_name" -e RESTORE_MATOMO_DATA=/restore/data \
  -e RESTORE_LIVE_SERVER_UUID="$live_server_uuid" \
  -e RESTORE_SENTINEL="$sentinel" matomo-backup /operations/restore.sh >/dev/null 2>&1; then
  echo 'Restore unexpectedly accepted the live Matomo data volume' >&2
  exit 1
fi

D0_RESTORE_ISOLATED=yes restore_run
[ "$(restore_admin "SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = 'matomo_restore'")" = 1 ]
[ "$(db_admin "SELECT COUNT(*) FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME = 'matomo_restore'")" = 0 ]
[ "$(restore_admin "SELECT COUNT(*) FROM matomo_restore.matomo_option WHERE option_name = 'd0_operations_sentinel' AND option_value = '$sentinel'")" = 1 ]
[ "$(restore_admin "SELECT COUNT(*) FROM matomo_restore.matomo_report WHERE deleted = 0")" = 0 ]
[ "$live_config_before" = "$($compose exec -T matomo sha256sum /var/www/html/config/config.ini.php | cut -d ' ' -f 1)" ]
# Reusing a nonempty restore target is refused instead of overwriting it.
if D0_RESTORE_ISOLATED=yes restore_run >/dev/null 2>&1; then
  echo 'Restore unexpectedly overwrote a nonempty restore volume' >&2
  exit 1
fi

# Restic ORs generation and age policies, so two recent snapshots would both
# survive. Age the already-restored routine snapshot and forget its original ID;
# the next real backup must then prune it while retaining the new publication.
restic_run "$repository" rewrite "$snapshot" --new-time '2000-01-01 00:00:00' --forget >/dev/null
# Finite private-repository retention and integrity checks follow publication.
$compose --profile operations run --rm --no-deps \
  -e RESTIC_REPOSITORY="$repository" -e D0_RETENTION_GENERATIONS=1 -e D0_RETENTION_DAYS=1 \
  matomo-backup >/dev/null
[ "$(snapshots)" = 1 ]
restic_run "$repository" check >/dev/null
metrics=$($compose exec -T matomo curl --fail --silent --show-error http://127.0.0.1:8080/d0-metrics.php)
[ "$(printf '%s\n' "$metrics" | grep -c '^d0_matomo_operation_last_success_timestamp_seconds{operation=')" = 3 ]
printf '%s\n' "$metrics" | grep -Eq '^d0_matomo_operation_last_success_timestamp_seconds\{operation="backup"\} [0-9]{1,10}$'
[ "$live_before" = "$(live_fingerprint)" ]
printf 'Matomo archive, finite retention, rights export/delete, protected pre-upgrade backup, real concurrent online backup, failure-closed configuration, and fresh isolated exact-sentinel restore passed.\n'
