#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/operations.sh
validate_retention
export MATOMO_ROOT="${MATOMO_ROOT:-/usr/src/matomo}"
export MATOMO_USER_PATH=/matomo-data
# bootstrap.php verifies the persisted settings before invoking the core purge;
# changed, disabled, or unreadable retention fails closed without deleting data.
php /operations/bootstrap.php retention
record_success retention
