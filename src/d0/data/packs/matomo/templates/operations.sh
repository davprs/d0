#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

matomo_data_path() {
  printf '%s' "${MATOMO_USER_PATH:-/matomo-data}"
}

validate_retention() {
  raw=${MATOMO_RAW_RETENTION_DAYS:?Missing finite raw retention}
  reports=${MATOMO_REPORT_RETENTION_MONTHS:?Missing finite report retention}
  case "$raw" in *[!0-9]*|'') echo 'Raw retention must be an integer number of days' >&2; return 2;; esac
  case "$reports" in *[!0-9]*|'') echo 'Report retention must be an integer number of months' >&2; return 2;; esac
  if [ "$raw" -lt 1 ] || [ "$raw" -gt 36500 ] || [ "$reports" -lt 2 ] || [ "$reports" -gt 1200 ]; then
    echo 'Retention is outside the supported finite bounds' >&2
    return 2
  fi
}

record_success() {
  operation=$1
  case "$operation" in archive|retention|backup) ;; *) echo 'Invalid operation metric name' >&2; return 2;; esac
  directory="$(matomo_data_path)/d0-operations"
  mkdir -p "$directory"
  temporary=$(mktemp "$directory/.${operation}.XXXXXX")
  trap 'rm -f "$temporary"' HUP INT TERM
  umask 027
  printf '%s %s\n' "$operation" "$(date -u +%s)" > "$temporary"
  chmod 0640 "$temporary"
  mv -f "$temporary" "$directory/${operation}.success"
  trap - HUP INT TERM
}
