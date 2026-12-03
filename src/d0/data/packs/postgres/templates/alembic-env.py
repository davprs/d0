# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Alembic uses only the migration identity, never the application runtime role."""

import os

from alembic import context
from sqlalchemy import create_engine

config = context.config
engine = create_engine(os.environ["MIGRATION_DATABASE_URL"], pool_pre_ping=True)
with engine.connect() as connection:
    connection.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION app_migration")
    connection.commit()
    context.configure(
        connection=connection,
        version_table="alembic_version",
        version_table_schema="app",
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()
