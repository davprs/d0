#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
compose="docker compose -f compose.yaml"
work=$(mktemp -d "${TMPDIR:-/tmp}/d0-operations.XXXXXX")
project=$($compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')
postgres_image=$($compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["postgres"]["image"])')
restore_name="${project}-restore-$$"
restore_volume="${restore_name}-data"
cleanup() {
  docker rm -f "$restore_name" >/dev/null 2>&1 || :
  docker volume rm "$restore_volume" >/dev/null 2>&1 || :
  rm -rf "$work"
}
trap cleanup EXIT HUP INT TERM
snapshots() {
  $compose --profile operations run --rm --no-deps --entrypoint restic \
    -e RESTIC_REPOSITORY=/repository -e RESTIC_PASSWORD_FILE=/run/secrets/restic-repository/credentials \
    postgres-backup snapshots --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))'
}
latest_snapshot() {
  $compose --profile operations run --rm --no-deps --entrypoint restic \
    -e RESTIC_REPOSITORY=/repository -e RESTIC_PASSWORD_FILE=/run/secrets/restic-repository/credentials \
    postgres-backup snapshots --json | python3 -c 'import json,sys; print(max(json.load(sys.stdin), key=lambda snapshot: snapshot["time"])["short_id"])'
}
sentinel=$(cat /proc/sys/kernel/random/uuid)
printf '%s\n' "INSERT INTO app.notes VALUES (gen_random_uuid()::text, 'operations-sentinel', :'sentinel', now(), now())" | $compose exec -T postgres psql -U postgres -d app -v ON_ERROR_STOP=1 --set=sentinel="$sentinel" >/dev/null
# A live query succeeds concurrently with online dump and globals collection.
$compose --profile operations run --rm --no-deps postgres-backup >"$work/online-backup.log" 2>&1 &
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
  -e RESTORE_SNAPSHOT="$snapshot" -e RESTORE_POSTGRES_HOST="$restore_name" \
  -e RESTORE_SENTINEL="$sentinel" postgres-backup /operations/restore.sh
printf '%s\n' "SELECT count(*) FROM app.notes WHERE title = 'operations-sentinel' AND content = :'sentinel'" | $compose exec -T postgres psql -U postgres -d app --set=sentinel="$sentinel" -At | grep -qx 1
if $compose exec -T postgres psql -U postgres -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = 'app_restore'" | grep -qx 1; then
  echo 'Restore promoted or created app_restore on the live instance' >&2
  exit 1
fi
before=$(snapshots)
if $compose --profile operations run --rm --no-deps -e POSTGRES_ADMIN_PASSWORD=definitely-wrong postgres-backup >"$work/wrong-db.log" 2>&1; then
  echo 'Backup unexpectedly succeeded with invalid database credentials' >&2
  exit 1
fi
test "$before" = "$(snapshots)"
if $compose --profile operations run --rm --no-deps -e RESTIC_PASSWORD=definitely-wrong postgres-backup >"$work/wrong-restic.log" 2>&1; then
  echo 'Backup unexpectedly succeeded with invalid restic credentials' >&2
  exit 1
fi
test "$before" = "$(snapshots)"
$compose --profile operations run --rm --no-deps \
  -e D0_RETENTION_GENERATIONS=1 -e D0_RETENTION_DAYS=0 postgres-backup >/dev/null
test "$(snapshots)" = 1
$compose --profile operations run --rm --no-deps --entrypoint restic \
  -e RESTIC_REPOSITORY=/repository -e RESTIC_PASSWORD_FILE=/run/secrets/restic-repository/credentials \
  postgres-backup check >/dev/null
printf 'Online encrypted backup, failure-closed collection/restic tests, last-good retention, and fresh isolated exact-sentinel restore passed.\n'
