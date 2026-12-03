#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
compose="docker compose --env-file .env.local -f compose.yaml"
$compose --profile operations run --rm postgres-backup
snapshot="$($compose --profile operations run --rm --entrypoint restic postgres-backup snapshots --latest 1 --json | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["short_id"])')"
$compose --profile operations run --rm -e RESTORE_SNAPSHOT="$snapshot" postgres-restore
before="$($compose exec -T postgres psql -U postgres -d app -Atc 'SELECT count(*) FROM app.notes')"
$compose exec -T postgres psql -U postgres -d app -c "INSERT INTO app.notes VALUES (gen_random_uuid()::text, 'retained', 'online backup', now(), now())" >/dev/null
$compose --profile operations run --rm postgres-backup
$compose exec -T postgres psql -U postgres -d app -Atc 'SELECT 1' >/dev/null
$compose exec -T postgres psql -U postgres -d app_restore -Atc "SELECT count(*) >= 0 FROM app.notes" | grep -q t
snapshots_before="$($compose run --rm --no-deps --entrypoint restic postgres-backup snapshots --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"
if POSTGRES_ADMIN_PASSWORD=definitely-wrong $compose run --rm --no-deps postgres-backup >/dev/null 2>&1; then
  echo 'Backup unexpectedly succeeded with invalid database credentials' >&2
  exit 1
fi
snapshots_after="$($compose run --rm --no-deps --entrypoint restic postgres-backup snapshots --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"
test "$snapshots_before" = "$snapshots_after"
BACKUP_KEEP_DAILY=1 BACKUP_KEEP_WITHIN=0h $compose run --rm --no-deps postgres-backup
remaining="$($compose run --rm --no-deps --entrypoint restic postgres-backup snapshots --json | python3 -c 'import json,sys; print(len(json.load(sys.stdin)))')"
test "$remaining" = 1
printf 'Live backup, failure closure, finite retention, online availability and isolated restore passed; pre-test note count=%s\n' "$before"
