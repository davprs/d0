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
    assert configurations
    assert len({entry["id"] for entry in configurations}) == len(configurations)
    assert {tuple(entry["modules"]) for entry in configurations} == valid_module_selections(release)


def representative_configurations() -> list[dict[str, object]]:
    """Smallest and largest selection per renderer and observability shape.

    The acceptance generator already double-generates and prunes every configuration
    (ADR 0018); this test adds deeper rendered-artifact assertions on a bounded sample.
    """
    shapes: dict[tuple[object, ...], list[dict[str, object]]] = {}
    for entry in EXPECTED_MATRIX["configurations"]:
        modules = set(entry["modules"])
        renderer = tuple(sorted(modules & {"angular-ssr", "angular-static"}))
        observability = tuple(sorted(modules & {"grafana", "matomo", "prometheus"}))
        shapes.setdefault((renderer, observability), []).append(entry)
    selected: dict[str, dict[str, object]] = {}
    for entries in shapes.values():
        ordered = sorted(entries, key=lambda entry: (len(entry["modules"]), entry["id"]))
        selected[ordered[0]["id"]] = ordered[0]
        selected[ordered[-1]["id"]] = ordered[-1]
    return [selected[key] for key in sorted(selected)]


@pytest.mark.parametrize(
    "configuration", representative_configurations(), ids=lambda entry: entry["id"]
)
def test_representative_configurations_pass_generation_and_pruning(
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
        artifact.target
        for name in selected
        for artifact in release.packs[name].artifacts
        if artifact.active(sorted(selected))
    }
    for name, pack in release.packs.items():
        for artifact in pack.artifacts:
            active = name in selected and artifact.active(sorted(selected))
            if active:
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
    assert acceptance["modules"]["angular"]["tests"]["command"] == "make browser-test"
    compose = yaml.load((first.destination / "compose.yaml").read_text())
    local = yaml.load((first.destination / "deploy/overlays/local.yaml").read_text())
    assert set(local["modules"]) == selected & {
        "api",
        "angular-static",
        "angular-ssr",
        "postgres",
        "redis",
        "prometheus",
        "grafana",
        "matomo",
    }
    catalog = yaml.load((first.destination / "deploy/catalog.yaml").read_text())
    expected_services = {
        name
        for group in ("services", "jobs", "operational_jobs")
        for name, entry in catalog.get(group, {}).items()
        if entry["module"] in selected
    }
    assert set(compose["services"]) == expected_services
    if "api" in selected:
        api = compose["services"]["api"]
        assert set(api.get("depends_on", {})) == {
            name
            for name, entry in (
                *catalog.get("services", {}).items(),
                *catalog.get("jobs", {}).items(),
            )
            if name in {"postgres", "postgres-migrate", "redis"}
        }
        environment = api.get("environment", {})
        assert environment["D0_SECRET_APP_RUNTIME_FILE"] == "/run/secrets/app-runtime/credentials"
        assert environment["D0_SECRET_REDIS_CREDENTIALS_FILE"] == (
            "/run/secrets/redis-credentials/credentials"
        )
    if selected & {"angular-static", "angular-ssr"}:
        frontend = compose["services"]["frontend"]
        expected_dependencies = {"api", "matomo"} & selected
        if "angular-ssr" in selected:
            expected_dependencies.add("frontend-ssr")
        assert set(frontend.get("depends_on", {})) == expected_dependencies
        assert local["images"]["frontend"] == "sample-frontend:local"
        if "angular-ssr" in selected:
            assert local["images"]["frontend-ssr"] == "sample-frontend-ssr:local"
            assert "frontend-ssr" not in local["exposures"]
        assert local["exposures"]["frontend"] == {
            "enabled": True,
            "host": "127.0.0.1",
            "port": 8080,
        }
        smoke = (first.destination / "scripts/smoke.sh").read_text()
        expected_root = "/usr/share/nginx/html"
        assert f"static_root={expected_root}" in smoke
        if "angular-static" in selected:
            nginx = (first.destination / "docker/nginx.conf").read_text()
            assert '"~*-[a-z0-9]{8}\\.(?:js|css|woff2?|png|jpe?g|webp|avif|svg)$"' in nginx
            assert "map $http_accept_language" not in nginx
            assert "js_set $d0_negotiated_locale d0.locale" in nginx
    for path in first.destination.rglob("*.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
