#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
umask 077
read_grafana_secret() {
  if [ ! -f "$1" ] || [ ! -s "$1" ] || ! grep -q '[^[:space:]]' "$1"; then
    echo 'Grafana secret files must be nonempty and not whitespace-only' >&2
    return 1
  fi
  cat "$1"
}
secret_key_file=${D0_SECRET_GRAFANA_SECRET_KEY_FILE:?Grafana secret key file is required}
GF_SECURITY_SECRET_KEY="$(read_grafana_secret "$secret_key_file")"
export GF_SECURITY_SECRET_KEY
if [ -n "${D0_SECRET_GRAFANA_ADMIN_FILE:-}" ]; then
  export GF_SECURITY_ADMIN_USER=admin
  GF_SECURITY_ADMIN_PASSWORD="$(read_grafana_secret "$D0_SECRET_GRAFANA_ADMIN_FILE")"
  export GF_SECURITY_ADMIN_PASSWORD
fi
if [ -n "${D0_SECRET_GRAFANA_OAUTH_FILE:-}" ]; then
  GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET="$(read_grafana_secret "$D0_SECRET_GRAFANA_OAUTH_FILE")"
  export GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET
  : "${D0_AUTH_ISSUER:?Grafana OIDC issuer is required}"
  : "${D0_SERVICE_KEYCLOAK_HOST:?Grafana internal Keycloak host is required}"
  issuer_path=$(printf '%s\n' "$D0_AUTH_ISSUER" | sed -nE \
    's|^https?://[^/]+(/auth/realms/[A-Za-z0-9_-]{1,128})$|\1|p')
  if [ -z "$issuer_path" ]; then
    echo 'Grafana OIDC issuer is not a validated Keycloak realm URL' >&2
    exit 1
  fi
  sed -i "s|\$D0_SERVICE_KEYCLOAK_HOST|$D0_SERVICE_KEYCLOAK_HOST|g" /etc/grafana/grafana.ini
  sed -i "s|\$D0_AUTH_ISSUER_PATH|$issuer_path|g" /etc/grafana/grafana.ini
  if grep -Eq '\$D0_SERVICE_|\$D0_AUTH_ISSUER_PATH' /etc/grafana/grafana.ini; then
    echo 'Grafana OIDC configuration contains an unresolved endpoint placeholder' >&2
    exit 1
  fi
fi
target=/etc/grafana/provisioning/datasources/d0.yml
sed "s|\$D0_SERVICE_PROMETHEUS_HOST|$D0_SERVICE_PROMETHEUS_HOST|g" \
  /etc/grafana/provisioning/datasources/d0.yml.template > "$target"
if grep -q '\$D0_SERVICE_' "$target"; then
  echo 'Grafana datasource contains an unresolved Prometheus host' >&2
  exit 1
fi
exec /run.sh
