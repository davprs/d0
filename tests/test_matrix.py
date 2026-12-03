# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Exhaustive valid fixture-matrix generation, pruning, and pack-check evidence."""

import json
import os
import shlex
import subprocess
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
    assert len(configurations) == 17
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
    selected_targets = {
        artifact.target for name in selected for artifact in release.packs[name].artifacts
    }
    for name in selected:
        for artifact in release.packs[name].artifacts:
            assert artifact.target in first.files, (configuration["id"], name, artifact.target)
    for name, pack in release.packs.items():
        if name in selected:
            continue
        for artifact in pack.artifacts:
            if artifact.target not in selected_targets:
                assert artifact.target not in first.files, (
                    configuration["id"],
                    name,
                    artifact.target,
                )

    yaml = YAML(typ="safe")
    module_config = yaml.load((first.destination / "config/modules.yaml").read_text())
    assert set(module_config["modules"]) == selected
    pyproject = (first.destination / "pyproject.toml").read_text()
    for dependency, version in release.locks.items():
        assert (f"{dependency}=={version}" in pyproject) == any(
            dependency in release.packs[name].dependencies for name in selected
        )

    acceptance = yaml.load((first.destination / "acceptance/modules.yaml").read_text())
    assert set(acceptance["modules"]) == selected
    commands = [
        acceptance["modules"][name]["tests"]["command"] for name in sorted(acceptance["modules"])
    ]

    workflow = yaml.load((first.destination / ".github/workflows/fixture.yml").read_text())
    assert set(workflow["jobs"]) == selected
    for name in selected:
        assert (
            workflow["jobs"][name]["steps"][0]["run"]
            == acceptance["modules"][name]["tests"]["command"]
        )

    for name, pack in release.packs.items():
        for contribution in pack.merges:
            if contribution.kind != "text":
                continue
            rendered = (first.destination / contribution.target).read_text(encoding="utf-8")
            section = contribution.value.strip("\n")
            assert (section in rendered) == (name in selected), (
                configuration["id"],
                name,
                contribution.target,
            )

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(first.destination / "src")
    for command in commands:
        # Commands come only from the trusted, release-owned fixture packs.
        completed = subprocess.run(  # noqa: S603
            shlex.split(command),
            cwd=first.destination,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
