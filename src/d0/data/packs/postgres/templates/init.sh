#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
export PGPASSWORD="$POSTGRES_ADMIN_PASSWORD"
psql -v ON_ERROR_STOP=1 -h postgres -U postgres -d postgres \
  --set=migration_password="$APP_MIGRATION_PASSWORD" \
  --set=runtime_password="$APP_RUNTIME_PASSWORD" \
  -f /operations/init.sql
