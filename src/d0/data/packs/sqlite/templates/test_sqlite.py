# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""SQLite fixture verification."""

from fixture_project.database import backend_name


def test_sqlite_fixture() -> None:
    assert backend_name() == "sqlite"
