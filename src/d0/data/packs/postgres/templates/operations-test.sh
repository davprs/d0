#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
compose="docker compose -f compose.yaml"
temporary_root=${D0_ACCEPTANCE_TMPDIR:-$PWD/.runtime}
mkdir -p "$temporary_root"
work=$(mktemp -d "$temporary_root/d0-operations.XXXXXX")
project=$($compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
postgres_image=$($compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["postgres"]["image"])')
run_id=$(cat /proc/sys/kernel/random/uuid | tr -d '-')
database="d0_operations_${run_id}"
repository=/repository/d0-operations-${run_id}
restore_name="d0-operations-restore-${run_id}"
restore_volume="${restore_name}-data"
cleanup() {
  original_status=$?
  trap - EXIT HUP INT TERM
  cleanup_status=0
  if docker ps -a --format '{{ "{{.Names}}" }}' >"$work/restore-containers"; then
    if grep -Fxq "$restore_name" "$work/restore-containers"; then
      if ! docker rm -f "$restore_name"; then
        echo 'Owned isolated restore container cleanup failed' >&2
        cleanup_status=1
      fi
    fi
  else
    echo 'Could not inventory the owned isolated restore container' >&2
    cleanup_status=1
  fi
  if docker volume ls --format '{{ "{{.Name}}" }}' >"$work/restore-volumes"; then
    if grep -Fxq "$restore_volume" "$work/restore-volumes"; then
      if ! docker volume rm "$restore_volume"; then
        echo 'Owned isolated restore volume cleanup failed' >&2
        cleanup_status=1
      fi
    fi
  else
    echo 'Could not inventory the owned isolated restore volume' >&2
    cleanup_status=1
  fi
  if ! $compose exec -T postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
    -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$database' AND pid <> pg_backend_pid();" \
    -c "DROP DATABASE IF EXISTS \"$database\";"; then
    echo 'Owned private operations database cleanup failed' >&2
    cleanup_status=1
  fi
  if remaining=$($compose exec -T postgres psql -U postgres -d postgres -At \
    -v ON_ERROR_STOP=1 -c "SELECT datname FROM pg_database WHERE datname = '$database';"); then
    if [ -n "$remaining" ]; then
      echo 'Owned private operations database remains after cleanup' >&2
      cleanup_status=1
    fi
  else
    echo 'Could not verify owned private operations database absence' >&2
    cleanup_status=1
  fi
  if ! $compose --profile operations run --rm --no-deps --entrypoint sh \
    -e D0_TEST_REPOSITORY="$repository" postgres-backup \
    -c 'rm -rf -- "$D0_TEST_REPOSITORY"'; then
    echo 'Owned private restic repository cleanup failed' >&2
    cleanup_status=1
  fi
  if ! $compose --profile operations run --rm --no-deps --entrypoint sh \
    -e D0_TEST_REPOSITORY="$repository" postgres-backup \
    -c 'test ! -e "$D0_TEST_REPOSITORY"'; then
    echo 'Owned private restic repository absence verification failed' >&2
    cleanup_status=1
  fi
  if docker ps -a --format '{{ "{{.Names}}" }}' >"$work/restore-containers-after"; then
    if grep -Fxq "$restore_name" "$work/restore-containers-after"; then
      echo 'Owned isolated restore container remains after cleanup' >&2
      cleanup_status=1
    fi
  else
    echo 'Could not verify owned isolated restore container absence' >&2
    cleanup_status=1
  fi
  if docker volume ls --format '{{ "{{.Name}}" }}' >"$work/restore-volumes-after"; then
    if grep -Fxq "$restore_volume" "$work/restore-volumes-after"; then
      echo 'Owned isolated restore volume remains after cleanup' >&2
      cleanup_status=1
    fi
  else
    echo 'Could not verify owned isolated restore volume absence' >&2
    cleanup_status=1
  fi
  if ! rm -rf "$work" || [ -e "$work" ]; then
    echo 'Owned operations temporary-directory cleanup failed' >&2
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
restic_json() {
  $compose --profile operations run --rm --no-deps --entrypoint restic \
    -e RESTIC_REPOSITORY="$1" -e RESTIC_PASSWORD_FILE=/run/secrets/restic-repository/credentials \
    postgres-backup snapshots --json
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
live_before=$(live_fingerprint)
sentinel=$(cat /proc/sys/kernel/random/uuid)
# Create only a private source database; never delete or rewrite application fixtures.
$compose exec -T postgres psql -U postgres -d postgres -v ON_ERROR_STOP=1 <<SQL >/dev/null
CREATE DATABASE "$database" OWNER app_migration;
REVOKE ALL ON DATABASE "$database" FROM PUBLIC;
GRANT CONNECT ON DATABASE "$database" TO app_runtime;
SQL
printf '%s\n' \
  "CREATE SCHEMA app;" \
  "CREATE TABLE app.notes (id text PRIMARY KEY, title text NOT NULL, content text NOT NULL, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL);" \
  "GRANT USAGE ON SCHEMA app TO app_runtime;" \
  "GRANT SELECT, INSERT, UPDATE, DELETE ON app.notes TO app_runtime;" \
  "INSERT INTO app.notes VALUES (gen_random_uuid()::text, 'operations-sentinel', :'sentinel', now(), now());" \
  | $compose exec -T postgres psql -U postgres -d "$database" -v ON_ERROR_STOP=1 --set=sentinel="$sentinel" >/dev/null
# A live query succeeds concurrently with online dump and globals collection.
$compose --profile operations run --rm --no-deps \
  -e D0_BACKUP_DATABASE="$database" -e RESTIC_REPOSITORY="$repository" \
  postgres-backup >"$work/online-backup.log" 2>&1 &
backup_pid=$!
$compose exec -T postgres psql -U postgres -d app -Atc 'SELECT 1' | grep -qx 1
wait "$backup_pid"
snapshot=$(latest_snapshot)
# Start a fresh, unexposed instance. Globals do not exist until the isolated restore replays them.
docker volume create "$restore_volume" >/dev/null
docker run -d --name "$restore_name" --network "${project}_backend" \
  --user 70:70 --volume "$restore_volume:/var/lib/postgresql" \
  --mount "type=bind,src=$PWD/.runtime/secrets/postgres-admin,dst=/run/secrets/admin,readonly" \
  -e POSTGRES_PASSWORD_FILE=/run/secrets/admin "$postgres_image" >/dev/null
attempts=0
until docker exec "$restore_name" pg_isready -U postgres -d postgres >/dev/null 2>&1; do
  attempts=$((attempts + 1))
  test "$attempts" -lt 60
  sleep 1
done
$compose --profile operations run --rm --no-deps \
  -e RESTIC_REPOSITORY="$repository" -e RESTORE_SNAPSHOT="$snapshot" \
  -e RESTORE_POSTGRES_HOST="$restore_name" -e RESTORE_SENTINEL="$sentinel" \
  postgres-backup /operations/restore.sh
if $compose exec -T postgres psql -U postgres -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = 'app_restore'" | grep -qx 1; then
  echo 'Restore promoted or created app_restore on the live instance' >&2
  exit 1
fi
before=$(snapshots)
if $compose --profile operations run --rm --no-deps \
  -e D0_BACKUP_DATABASE="$database" -e RESTIC_REPOSITORY="$repository" \
  -e POSTGRES_ADMIN_PASSWORD=definitely-wrong postgres-backup >"$work/wrong-db.log" 2>&1; then
  echo 'Backup unexpectedly succeeded with invalid database credentials' >&2
  exit 1
fi
test "$before" = "$(snapshots)"
if $compose --profile operations run --rm --no-deps \
  -e D0_BACKUP_DATABASE="$database" -e RESTIC_REPOSITORY="$repository" \
  -e RESTIC_PASSWORD=definitely-wrong postgres-backup >"$work/wrong-restic.log" 2>&1; then
  echo 'Backup unexpectedly succeeded with invalid restic credentials' >&2
  exit 1
fi
test "$before" = "$(snapshots)"
$compose --profile operations run --rm --no-deps \
  -e D0_BACKUP_DATABASE="$database" -e RESTIC_REPOSITORY="$repository" \
  -e D0_RETENTION_GENERATIONS=1 -e D0_RETENTION_DAYS=0 postgres-backup >/dev/null
test "$(snapshots)" = 1
$compose --profile operations run --rm --no-deps --entrypoint restic \
  -e RESTIC_REPOSITORY="$repository" -e RESTIC_PASSWORD_FILE=/run/secrets/restic-repository/credentials \
  postgres-backup check >/dev/null
test "$live_before" = "$(live_fingerprint)"
printf 'Private online encrypted backup, failure-closed collection/restic tests, isolated retention, default-repository preservation, and fresh exact-sentinel restore passed.\n'
