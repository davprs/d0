#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

postgres_admin_password() {
  if [ -n "${POSTGRES_ADMIN_PASSWORD:-}" ]; then
    printf '%s' "$POSTGRES_ADMIN_PASSWORD"
  else
    cat "${D0_SECRET_POSTGRES_ADMIN_FILE:?Missing postgres-admin secret reference}"
  fi
}

app_migration_password() {
  if [ -n "${APP_MIGRATION_PASSWORD:-}" ]; then
    printf '%s' "$APP_MIGRATION_PASSWORD"
  else
    cat "${D0_SECRET_APP_MIGRATION_FILE:?Missing app-migration secret reference}"
  fi
}

app_runtime_password() {
  if [ -n "${APP_RUNTIME_PASSWORD:-}" ]; then
    printf '%s' "$APP_RUNTIME_PASSWORD"
  else
    cat "${D0_SECRET_APP_RUNTIME_FILE:?Missing app-runtime secret reference}"
  fi
}

restic_password() {
  if [ -n "${RESTIC_PASSWORD:-}" ]; then
    printf '%s' "$RESTIC_PASSWORD"
  else
    cat "${D0_SECRET_RESTIC_REPOSITORY_FILE:?Missing restic-repository secret reference}"
  fi
}
