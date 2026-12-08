#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
# Populate a new retained document root from the pinned, verified Matomo source.
cd /var/www/html
/entrypoint.sh true
# Also add pack-owned endpoints when an older retained document root is reused.
rm -f /var/www/html/d0-health.php /var/www/html/d0-metrics.php
cp /usr/src/matomo/d0-health.php /var/www/html/d0-health.php
cp /usr/src/matomo/d0-metrics.php /var/www/html/d0-metrics.php
. /etc/apache2/envvars
export APACHE_RUN_DIR=/tmp/apache2
export APACHE_LOCK_DIR=/tmp/apache2
export APACHE_LOG_DIR=/tmp/apache2
export APACHE_PID_FILE=/tmp/apache2/apache2.pid
mkdir -p "$APACHE_RUN_DIR" "$APACHE_LOCK_DIR" "$APACHE_LOG_DIR"
rm -f "$APACHE_PID_FILE"
exec apache2 -DFOREGROUND
