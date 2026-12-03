# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Exhaustive real-pack matrix generation, determinism, and pruning evidence."""

import json
from importlib import resources
from itertools import combinations
from pathlib import Path

import pytest
from conftest import tracked_tree, write_profile
from ruamel.yaml import YAML

from d0.catalog import Release
from d0.errors import ProfileError
from d0.generator import generate_project
from d0.profile import ProjectProfile

with resources.files("d0").joinpath("data/expected-matrix.json").open(encoding="utf-8") as stream:
    EXPECTED_MATRIX = json.load(stream)


def valid_module_selections(release: Release) -> set[tuple[str, ...]]:
    optional = sorted(set(release.packs) - {release.catalog.base_pack})
    valid: set[tuple[str, ...]] = set()
    for count in range(len(optional) + 1):
        for selected in combinations(optional, count):
            profile = ProjectProfile(
                schema_version=1, project={"name": "matrix"}, modules=list(selected)
            )
            try:
                resolved = release.normalize(profile)
            except ProfileError:
                continue
            valid.add(tuple(resolved.modules))
    return valid


def test_expected_manifest_exactly_matches_dependency_closure() -> None:
    release = Release.bundled()
    configurations = EXPECTED_MATRIX["configurations"]
    assert EXPECTED_MATRIX["release"] == release.catalog.release
    assert EXPECTED_MATRIX["catalog_version"] == release.catalog.catalog_version
    assert len(configurations) == 16
    assert len({entry["id"] for entry in configurations}) == len(configurations)
    assert {tuple(entry["modules"]) for entry in configurations} == valid_module_selections(release)


@pytest.mark.parametrize(
    "configuration", EXPECTED_MATRIX["configurations"], ids=lambda entry: entry["id"]
)
def test_every_expected_configuration_passes_generation_and_pruning(
    tmp_path: Path, configuration: dict[str, object]
) -> None:
    release = Release.bundled()
    selected = set(configuration["modules"])
    user_modules = sorted(selected - {release.catalog.base_pack})
    profile = write_profile(tmp_path / "d0.yaml", user_modules)
    first = generate_project(profile, tmp_path / "first", release=release)
    second = generate_project(profile, tmp_path / "second", release=release)

    assert first.profile.modules == sorted(selected)
    assert tracked_tree(first.destination) == tracked_tree(second.destination)
    expected_dependencies = {
        dependency: release.locks[dependency]
        for dependency in {
            dependency for name in selected for dependency in release.packs[name].dependencies
        }
    }
    assert first.profile.dependencies == dict(sorted(expected_dependencies.items()))

    selected_targets = {
        artifact.target for name in selected for artifact in release.packs[name].artifacts
    }
    for name, pack in release.packs.items():
        for artifact in pack.artifacts:
            if name in selected:
                assert artifact.target in first.files, (configuration["id"], artifact.target)
            elif artifact.target not in selected_targets:
                assert artifact.target not in first.files, (
                    configuration["id"],
                    artifact.target,
                )

    yaml = YAML(typ="safe")
    module_config = yaml.load((first.destination / "config/modules.yaml").read_text())
    assert set(module_config["modules"]) == selected
    acceptance = yaml.load((first.destination / "acceptance/modules.yaml").read_text())
    assert set(acceptance["modules"]) == selected
    compose = yaml.load((first.destination / "compose.yaml").read_text())
    expected_services = {
        service
        for service, module in (
            ("api", "api"),
            ("frontend", "angular-static"),
            ("postgres", "postgres"),
            ("postgres-init", "postgres"),
            ("postgres-migrate", "postgres"),
            ("postgres-backup", "postgres"),
            ("postgres-restore", "postgres"),
            ("redis", "redis"),
        )
        if module in selected
    }
    assert set(compose["services"]) == expected_services
    if "api" in selected:
        api = compose["services"]["api"]
        assert set(api.get("depends_on", {})) == {
            service
            for service, module in (
                ("postgres", "postgres"),
                ("postgres-migrate", "postgres"),
                ("redis", "redis"),
            )
            if module in selected
        }
        assert set(api.get("environment", {})) == {
            variable
            for variable, module in (("APP_DATABASE_URL", "postgres"), ("REDIS_URL", "redis"))
            if module in selected
        }
    if "angular-static" in selected:
        frontend = compose["services"]["frontend"]
        assert set(frontend.get("depends_on", {})) == ({"api"} if "api" in selected else set())
    for path in first.destination.rglob("*.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
