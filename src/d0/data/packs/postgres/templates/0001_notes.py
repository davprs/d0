# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Create the application schema and grant least-privilege runtime access."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_notes"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION app_migration")
    op.create_table(
        "notes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content", sa.String(10000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema="app",
    )
    op.execute("GRANT USAGE ON SCHEMA app TO app_runtime")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA app TO app_runtime")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE app_migration IN SCHEMA app "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_runtime"
    )


def downgrade() -> None:
    op.drop_table("notes", schema="app")
    op.execute("DROP SCHEMA IF EXISTS app CASCADE")
