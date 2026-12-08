#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

matomo_db_admin_password() {
  if [ -n "${MATOMO_DB_ADMIN_PASSWORD:-}" ]; then
    printf '%s' "$MATOMO_DB_ADMIN_PASSWORD"
  else
    cat "${D0_SECRET_MATOMO_DB_ADMIN_FILE:?Missing matomo-db-admin secret reference}"
  fi
}

matomo_db_runtime_password() {
  if [ -n "${MATOMO_DB_RUNTIME_PASSWORD:-}" ]; then
    printf '%s' "$MATOMO_DB_RUNTIME_PASSWORD"
  else
    cat "${D0_SECRET_MATOMO_DB_RUNTIME_FILE:?Missing matomo-db-runtime secret reference}"
  fi
}

matomo_db_backup_password() {
  if [ -n "${MATOMO_DB_BACKUP_PASSWORD:-}" ]; then
    printf '%s' "$MATOMO_DB_BACKUP_PASSWORD"
  else
    cat "${D0_SECRET_MATOMO_DB_BACKUP_FILE:?Missing matomo-db-backup secret reference}"
  fi
}

matomo_admin_password() {
  if [ -n "${MATOMO_ADMIN_PASSWORD:-}" ]; then
    printf '%s' "$MATOMO_ADMIN_PASSWORD"
  else
    cat "${D0_SECRET_MATOMO_ADMIN_FILE:?Missing matomo-admin secret reference}"
  fi
}

matomo_restic_password() {
  if [ -n "${RESTIC_PASSWORD:-}" ]; then
    printf '%s' "$RESTIC_PASSWORD"
  else
    cat "${D0_SECRET_MATOMO_RESTIC_REPOSITORY_FILE:?Missing matomo-restic-repository secret reference}"
  fi
}
