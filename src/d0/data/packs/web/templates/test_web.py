# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Web fixture verification."""

from fixture_project.database import backend_name
from fixture_project.web import fixture_name


def test_web_and_database_fixtures_are_composed() -> None:
    assert fixture_name() == "web"
    assert backend_name() in {"postgres", "sqlite"}
