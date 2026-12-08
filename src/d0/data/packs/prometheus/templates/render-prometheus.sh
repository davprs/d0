#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
umask 077
rendered=/tmp/prometheus.yml
cp /etc/prometheus/prometheus.yml.template "$rendered"
for variable in $(env | sed -n 's/^\(D0_SERVICE_[A-Z0-9_]*_HOST\)=.*/\1/p'); do
  eval "host=\${$variable}"
  sed -i "s|\$$variable|$host|g" "$rendered"
done
if grep -q '\$D0_SERVICE_' "$rendered"; then
  echo 'Prometheus configuration contains an unresolved service host' >&2
  exit 1
fi
exec /bin/prometheus \
  --config.file="$rendered" \
  --storage.tsdb.path=/prometheus \
  --storage.tsdb.retention.time="$PROMETHEUS_RETENTION_TIME" \
  --storage.tsdb.retention.size="$PROMETHEUS_RETENTION_SIZE"
