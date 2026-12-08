#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
umask 077

action=${1:-}
case "$action" in export|delete) ;; *) echo 'Usage: rights.sh export|delete --site NUMERIC_ID --visit NUMERIC_ID [--output PATH]' >&2; exit 2;; esac
shift
site=
visit=
output=
while [ "$#" -gt 0 ]; do
  case "$1" in
    --site) [ "$#" -ge 2 ] || exit 2; site=$2; shift 2;;
    --visit) [ "$#" -ge 2 ] || exit 2; visit=$2; shift 2;;
    --output) [ "$#" -ge 2 ] || exit 2; output=$2; shift 2;;
    *) echo 'Unknown rights argument' >&2; exit 2;;
  esac
done
case "$site" in *[!0-9]*|'') echo 'Rights site ID must be numeric' >&2; exit 2;; esac
case "$visit" in *[!0-9]*|'') echo 'Rights visit ID must be numeric' >&2; exit 2;; esac
if [ "$site" -lt 1 ] || [ "$visit" -lt 1 ] || [ "$site" -gt 9223372036854775807 ] || [ "$visit" -gt 9223372036854775807 ]; then
  echo 'Rights identifiers are outside the supported range' >&2
  exit 2
fi
if [ "$action" = export ]; then
  [ -n "$output" ] || { echo 'Export requires an explicit new output path' >&2; exit 2; }
  if [ -e "$output" ] || [ -L "$output" ]; then
    echo 'Export output already exists' >&2
    exit 2
  fi
  set -- export "$site" "$visit" "$output"
else
  [ -z "$output" ] || { echo 'Delete does not accept an output path' >&2; exit 2; }
  set -- delete "$site" "$visit"
fi
export MATOMO_ROOT="${MATOMO_ROOT:-/usr/src/matomo}"
export MATOMO_USER_PATH=/matomo-data
completed=false
cleanup() {
  status=$?
  trap - EXIT HUP INT TERM
  if [ "$completed" != true ] && [ -n "$output" ]; then
    rm -f -- "$output"
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
# Only numeric descriptors cross this interface. Returned visitor rows are never logged.
php /operations/bootstrap.php rights "$@"
completed=true
trap - EXIT HUP INT TERM
printf 'Matomo rights %s completed for one validated visit descriptor.\n' "$action"
