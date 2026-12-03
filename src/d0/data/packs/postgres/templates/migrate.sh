#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
cd /app
export MIGRATION_DATABASE_URL="postgresql+psycopg://app_migration:${APP_MIGRATION_PASSWORD}@postgres:5432/app"
alembic -c /app/db/alembic.ini upgrade head
