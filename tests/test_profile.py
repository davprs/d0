# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Strict profile, dependency-closure, variant, and canonicalization tests."""

from pathlib import Path

import pytest
from conftest import write_profile

from d0.catalog import CATALOG_VERSION, LOCK_VERSION, PACK_FORMAT_VERSION, Release
from d0.errors import ProfileError
from d0.profile import PROFILE_SCHEMA_VERSION, load_profile, parse_profile


def test_normalized_profile_is_canonical_and_dependency_closed(tmp_path: Path) -> None:
    release = Release.bundled()
    first = release.normalize(
        load_profile(write_profile(tmp_path / "one.yaml", ["worker", "postgres", "cache-redis"]))
    )
    second = release.normalize(
        load_profile(write_profile(tmp_path / "two.yaml", ["cache-redis", "worker", "postgres"]))
    )

    assert first.modules == ["cache-redis", "core", "postgres", "web", "worker"]
    assert first.to_yaml() == second.to_yaml()
    assert first.schema_version == PROFILE_SCHEMA_VERSION
    assert first.pack_format == PACK_FORMAT_VERSION
    assert first.catalog.catalog_version == CATALOG_VERSION
    assert first.catalog.lock_version == LOCK_VERSION
    assert first.dependencies == {
        "d0-fixture-cache-redis": "1.0.0",
        "d0-fixture-core": "1.0.0",
        "d0-fixture-postgres": "1.0.0",
        "d0-fixture-web": "1.0.0",
        "d0-fixture-worker": "1.0.0",
    }


def test_base_pack_is_added_to_an_empty_feature_selection() -> None:
    normalized = Release.bundled().normalize(
        parse_profile({"schema_version": 1, "project": {"name": "empty"}, "modules": []})
    )
    assert normalized.modules == ["core"]
    assert normalized.dependencies == {"d0-fixture-core": "1.0.0"}


def test_missing_required_variant_is_actionable() -> None:
    profile = parse_profile(
        {"schema_version": 1, "project": {"name": "sample"}, "modules": ["web"]}
    )
    with pytest.raises(ProfileError, match="database.*exactly one.*postgres.*sqlite"):
        Release.bundled().normalize(profile)


def test_multiple_required_variants_are_rejected() -> None:
    profile = parse_profile(
        {
            "schema_version": 1,
            "project": {"name": "sample"},
            "modules": ["web", "postgres", "sqlite"],
        }
    )
    with pytest.raises(ProfileError, match="database.*exactly one"):
        Release.bundled().normalize(profile)


def test_worker_requires_cache_and_rejects_sqlite_conflict() -> None:
    without_cache = parse_profile(
        {"schema_version": 1, "project": {"name": "sample"}, "modules": ["worker", "postgres"]}
    )
    with pytest.raises(ProfileError, match="cache.*exactly one"):
        Release.bundled().normalize(without_cache)

    conflicting = parse_profile(
        {
            "schema_version": 1,
            "project": {"name": "sample"},
            "modules": ["worker", "sqlite", "cache-memory"],
        }
    )
    with pytest.raises(ProfileError, match="conflict.*sqlite.*worker"):
        Release.bundled().normalize(conflicting)


def test_unknown_module_is_rejected() -> None:
    profile = parse_profile(
        {"schema_version": 1, "project": {"name": "sample"}, "modules": ["unknown"]}
    )
    with pytest.raises(ProfileError, match="Unknown module 'unknown'"):
        Release.bundled().normalize(profile)


@pytest.mark.parametrize("key", ["secrets", "environment", "design", "dependencies", "versions"])
def test_non_profile_values_are_rejected_without_echoing_input(key: str) -> None:
    secret = "do-not-echo-this-value"
    data = {
        "schema_version": 1,
        "project": {"name": "sample"},
        "modules": [],
        key: {"token": secret},
    }
    with pytest.raises(ProfileError) as caught:
        parse_profile(data)
    message = str(caught.value)
    assert f"{key}: Extra inputs are not permitted" in message
    assert secret not in message
    assert "do-not-echo" not in message


def test_nested_environment_and_dependency_versions_are_rejected() -> None:
    with pytest.raises(ProfileError, match="project.environment.*Extra inputs"):
        parse_profile(
            {
                "schema_version": 1,
                "project": {"name": "sample", "environment": "production"},
                "modules": [],
            }
        )
    with pytest.raises(ProfileError, match="modules.0.*string"):
        parse_profile(
            {
                "schema_version": 1,
                "project": {"name": "sample"},
                "modules": [{"name": "web", "version": "9.9.9"}],
            }
        )


def test_schema_version_and_types_are_strict() -> None:
    with pytest.raises(ProfileError, match="schema_version"):
        parse_profile({"schema_version": 2, "project": {"name": "sample"}, "modules": []})
    with pytest.raises(ProfileError, match="project.name.*string"):
        parse_profile({"schema_version": 1, "project": {"name": 123}, "modules": []})
    with pytest.raises(ProfileError, match="modules.*duplicates"):
        parse_profile(
            {
                "schema_version": 1,
                "project": {"name": "sample"},
                "modules": ["core", "core"],
            }
        )


def test_invalid_yaml_diagnostic_has_location_but_no_source_line(tmp_path: Path) -> None:
    path = tmp_path / "d0.yaml"
    path.write_text("schema_version: 1\nsecret: [do-not-echo\n", encoding="utf-8")
    with pytest.raises(ProfileError) as caught:
        load_profile(path)
    assert "line" in str(caught.value)
    assert "do-not-echo" not in str(caught.value)
