# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Worker fixture verification."""

from fixture_project.worker import worker_identity


def test_worker_dependency_closure() -> None:
    assert worker_identity() == ("web", "cache-redis") or worker_identity() == (
        "web",
        "cache-memory",
    )
