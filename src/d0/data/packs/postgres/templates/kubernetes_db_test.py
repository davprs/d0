# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only Kubernetes PostgreSQL authentication and runtime DDL denial checks."""

import os
from pathlib import Path

from sqlalchemy import URL, create_engine, text
from sqlalchemy.exc import SQLAlchemyError


def password(environment_name: str) -> str:
    return Path(os.environ[environment_name]).read_text(encoding="utf-8").strip()


host = os.environ["D0_SERVICE_POSTGRES_HOST"]
runtime_url = URL.create(
    "postgresql+psycopg",
    username="app_runtime",
    password=password("D0_SECRET_APP_RUNTIME_FILE"),
    host=host,
    port=5432,
    database="app",
)
wrong_password = os.environ.get("D0_TEST_WRONG_PASSWORD", "definitely-wrong")
wrong_url = runtime_url.set(password=wrong_password)
wrong_engine = create_engine(wrong_url, pool_pre_ping=True)
try:
    wrong_engine.connect()
except SQLAlchemyError:
    pass
else:
    raise AssertionError("PostgreSQL accepted a wrong runtime password")
finally:
    wrong_engine.dispose()

engine = create_engine(runtime_url, pool_pre_ping=True)
try:
    with engine.connect() as connection:
        if connection.execute(text("SELECT 1")).scalar_one() != 1:
            raise AssertionError("PostgreSQL runtime connectivity check failed")
        try:
            connection.execute(text("CREATE TABLE app.runtime_ddl_denied (id integer)"))
        except SQLAlchemyError:
            connection.rollback()
        else:
            raise AssertionError("The runtime role executed DDL")
finally:
    engine.dispose()
print("Kubernetes wrong-password and runtime DDL denial checks passed")
