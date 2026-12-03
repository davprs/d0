# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""In-memory cache fixture verification."""

from fixture_project.cache import cache_name


def test_memory_cache_fixture() -> None:
    assert cache_name() == "cache-memory"
