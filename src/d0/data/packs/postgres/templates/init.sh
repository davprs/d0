#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/secrets.sh
export PGPASSWORD="$(postgres_admin_password)"
psql -v ON_ERROR_STOP=1 -h "${D0_SERVICE_POSTGRES_HOST:-postgres}" -U postgres -d postgres \
  --set=migration_password="$(app_migration_password)" \
  --set=runtime_password="$(app_runtime_password)" \
  -f /operations/init.sql
