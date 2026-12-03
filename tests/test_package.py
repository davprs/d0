# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Package and unsupported-development-build smoke tests."""

import importlib.metadata

import pytest

from d0 import __version__
from d0.__main__ import main


def test_distribution_version_matches_package() -> None:
    assert importlib.metadata.version("d0") == __version__
    assert __version__.startswith("0.")


def test_entry_point_does_not_claim_generator_support(capsys: pytest.CaptureFixture[str]) -> None:
    assert main() == 0
    output = capsys.readouterr().out
    assert __version__ in output
    assert "unsupported development build" in output
    assert "generator not implemented" in output
