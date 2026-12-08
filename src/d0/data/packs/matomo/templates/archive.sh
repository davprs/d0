#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/operations.sh
export MATOMO_USER_PATH=/matomo-data
export MATOMO_ROOT="${MATOMO_ROOT:-/usr/src/matomo}"
lock=/matomo-data/d0-operations/archive.lock
mkdir -p /matomo-data/d0-operations
# The kernel releases this advisory lock on process death, including SIGKILL and
# container teardown; the retained pathname is only a lock target, not lock state.
exec 9>"$lock"
if ! flock --nonblock 9; then
  echo 'Another Matomo archive operation is active; refusing concurrent archiving' >&2
  exit 1
fi
cd "$MATOMO_ROOT"
php /operations/console.php core:archive --no-ansi --disable-scheduled-tasks --concurrent-archivers=1 \
  --php-cli-options='-d auto_prepend_file=/operations/user-path.php' \
  --url="http://${D0_SERVICE_MATOMO_HOST:-matomo}:8080"
record_success archive
