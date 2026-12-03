# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Distribution and bundled package-data smoke tests."""

import importlib.metadata

from d0 import __version__
from d0.catalog import Release


def test_distribution_version_matches_package() -> None:
    assert importlib.metadata.version("d0") == __version__
    assert __version__.startswith("0.")


def test_release_catalog_locks_packs_and_templates_are_package_data() -> None:
    release = Release.bundled()
    assert release.catalog.release == __version__
    assert release.templates
    assert release.locks
