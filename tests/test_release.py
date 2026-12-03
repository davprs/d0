# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Release/catalog integrity and non-executable Module Pack validation."""

from pathlib import Path

import pytest
from conftest import update_yaml

from d0 import __version__
from d0.catalog import Release
from d0.errors import ReleaseError


def test_bundled_release_coordinates_and_locks_are_complete() -> None:
    release = Release.bundled()
    assert release.catalog.release == __version__
    assert set(release.packs) == set(release.catalog.packs)
    for pack in release.packs.values():
        assert pack.pack_format == release.catalog.pack_format
        assert set(pack.dependencies) <= set(release.locks)
        assert not hasattr(pack, "hooks")


def test_missing_required_pack_declaration_fails(bundled_release_copy: Path) -> None:
    pack_path = bundled_release_copy / "packs/core/pack.yaml"

    def add_missing_requirement(data: object) -> None:
        assert isinstance(data, dict)
        data["requires"] = ["not-declared"]

    update_yaml(pack_path, add_missing_requirement)
    with pytest.raises(ReleaseError, match="core.*missing module declaration.*not-declared"):
        Release.from_path(bundled_release_copy)


def test_catalog_directory_disagreement_fails(bundled_release_copy: Path) -> None:
    catalog_path = bundled_release_copy / "catalog.yaml"

    def remove_declaration(data: object) -> None:
        assert isinstance(data, dict)
        data["packs"].remove("web")

    update_yaml(catalog_path, remove_declaration)
    with pytest.raises(ReleaseError, match="Catalog and pack directories disagree"):
        Release.from_path(bundled_release_copy)


def test_missing_lock_fails(bundled_release_copy: Path) -> None:
    lock_path = bundled_release_copy / "locks.yaml"

    def remove_lock(data: object) -> None:
        assert isinstance(data, dict)
        del data["dependencies"]["d0-fixture-web"]

    update_yaml(lock_path, remove_lock)
    with pytest.raises(ReleaseError, match="web.*d0-fixture-web.*no release lock"):
        Release.from_path(bundled_release_copy)


def test_unknown_pack_keys_and_executable_hooks_fail(bundled_release_copy: Path) -> None:
    pack_path = bundled_release_copy / "packs/core/pack.yaml"

    def add_hook(data: object) -> None:
        assert isinstance(data, dict)
        data["hooks"] = ["python arbitrary.py"]

    update_yaml(pack_path, add_hook)
    with pytest.raises(ReleaseError, match="hooks.*Extra inputs are not permitted"):
        Release.from_path(bundled_release_copy)


def test_pack_format_is_independently_validated(bundled_release_copy: Path) -> None:
    pack_path = bundled_release_copy / "packs/core/pack.yaml"

    def change_format(data: object) -> None:
        assert isinstance(data, dict)
        data["pack_format"] = 99

    update_yaml(pack_path, change_format)
    with pytest.raises(ReleaseError, match="core.*pack format 99.*catalog requires 1"):
        Release.from_path(bundled_release_copy)


def test_output_path_traversal_is_rejected(bundled_release_copy: Path) -> None:
    pack_path = bundled_release_copy / "packs/core/pack.yaml"

    def add_traversal(data: object) -> None:
        assert isinstance(data, dict)
        data["artifacts"][0]["target"] = "../outside"

    update_yaml(pack_path, add_traversal)
    with pytest.raises(ReleaseError, match="target.*normalized relative path"):
        Release.from_path(bundled_release_copy)
