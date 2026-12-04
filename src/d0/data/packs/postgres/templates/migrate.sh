#!/bin/sh
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
set -eu
. /operations/secrets.sh
cd /app
python - "$(app_migration_password)" <<'PY'
import os
from sqlalchemy import URL

os.environ["MIGRATION_DATABASE_URL"] = URL.create(
    "postgresql+psycopg",
    username="app_migration",
    password=os.sys.argv[1],
    host=os.environ.get("D0_SERVICE_POSTGRES_HOST", "postgres"),
    port=5432,
    database="app",
).render_as_string(hide_password=False)
os.execlp("alembic", "alembic", "-c", "/app/db/alembic.ini", "upgrade", "head")
PY
