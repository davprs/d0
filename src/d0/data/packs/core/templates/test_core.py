# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Core fixture verification."""

from fixture_project.core import selected_modules


def test_core_is_always_retained() -> None:
    assert "core" in selected_modules()
