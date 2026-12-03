# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Redis cache fixture verification."""

from fixture_project.cache import cache_name


def test_redis_cache_fixture() -> None:
    assert cache_name() == "cache-redis"
