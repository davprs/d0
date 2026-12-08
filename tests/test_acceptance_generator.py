# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""The real generator fixture packs execute through the shared acceptance harness."""

import json
from importlib import resources
from pathlib import Path

import pytest

from d0.acceptance.generator import GeneratorAdapter
from d0.acceptance.matrix import ExpectedMatrix
from d0.acceptance.runner import ConfigurationRunner
from d0.catalog import Release
from d0.profile import ProjectProfile

CANONICAL_MANIFEST = Path(__file__).parent.parent / "acceptance" / "expected-matrix.json"
MANIFEST = Path(__file__).parent.parent / "acceptance" / "generator-matrix.json"
REVISION = "b" * 40
CANONICAL_SELECTION = ("angular-static", "api", "core", "postgres", "redis")
REQUIRED_LIFECYCLE_ARTIFACTS = {
    "scripts/compose-test.sh",
    "scripts/kubernetes-test.sh",
    "scripts/postgres/kubernetes_db_test.py",
}
OBSERVABILITY = {"grafana", "matomo", "prometheus"}
RENDERERS = ("angular-ssr", "angular-static")
OBSERVABILITY_SHAPES = (
    (),
    ("prometheus",),
    ("grafana", "prometheus"),
    ("matomo",),
    ("matomo", "prometheus"),
    ("grafana", "matomo", "prometheus"),
)


@pytest.mark.parametrize("manifest", (CANONICAL_MANIFEST, MANIFEST))
def test_generator_matrix_exactly_matches_bundled_valid_configurations(manifest: Path) -> None:
    matrix = ExpectedMatrix.load(manifest)
    for reference in ("core/live-compose", "core/live-kubernetes"):
        assert matrix.checks[reference].timeout_seconds == 3600
    if manifest == MANIFEST:
        assert matrix.checks["angular/production-browser"].timeout_seconds == 3600
    with (
        resources.files("d0").joinpath("data/expected-matrix.json").open(encoding="utf-8") as stream
    ):
        expected = json.load(stream)
    expected_configurations = (
        1 if manifest == CANONICAL_MANIFEST else len(expected["configurations"])
    )
    assert len(matrix.configurations) == expected_configurations
    assert set(expected["required_checks"]) == {
        "deterministic-generation",
        "pruning",
        "generated-tests",
        "live-compose",
        "live-kubernetes",
    }
    assert matrix.configurations
    release = Release.bundled()
    pack_artifact_targets = {
        artifact.target for pack in release.packs.values() for artifact in pack.artifacts
    }
    actual: set[tuple[str, ...]] = set()
    for configuration in matrix.configurations:
        modules = {
            *configuration.selection.features,
            *configuration.selection.variant_map.values(),
        }
        actual.add(tuple(sorted(modules)))
        for name in modules:
            assert f"{name}/generated-tests" in configuration.checks
        pruning = matrix.checks[f"{configuration.id}/pruning"]
        resolved = release.normalize(
            ProjectProfile(schema_version=1, project={"name": "matrix"}, modules=sorted(modules))
        )
        resolved_modules = set(resolved.modules)
        selected_targets = {
            artifact.target
            for name in resolved_modules
            for artifact in release.packs[name].artifacts
            if artifact.active(sorted(resolved_modules))
        }
        assertions = {assertion.path: assertion.present for assertion in pruning.assertions}
        assert assertions.keys() >= selected_targets, configuration.id
        assert assertions.keys() >= REQUIRED_LIFECYCLE_ARTIFACTS
        for path in REQUIRED_LIFECYCLE_ARTIFACTS:
            assert assertions[path] is True
        for path, present in assertions.items():
            if path in pack_artifact_targets:
                # Shared-pack artifacts must follow the selected union, not one pack's ownership.
                assert present == (path in selected_targets), (configuration.id, path)
    expected_selections = {tuple(entry["modules"]) for entry in expected["configurations"]}
    assert actual == (
        {CANONICAL_SELECTION} if manifest == CANONICAL_MANIFEST else expected_selections
    )
    expected_live = {"core/live-compose", "core/live-kubernetes"}
    if manifest == MANIFEST:
        expected_live.add("angular/production-browser")
    live_shapes = []
    for configuration in matrix.configurations:
        live = expected_live & set(configuration.checks)
        assert live in (set(), expected_live), configuration.id
        if not live:
            continue
        features = set(configuration.selection.features)
        renderer = next(iter({"angular-static", "angular-ssr"} & features))
        live_shapes.append((renderer, tuple(sorted(features & OBSERVABILITY))))
    # ADR 0018: live runtime evidence covers every runtime-relevant shape exactly once.
    assert sorted(live_shapes) == sorted(
        {("angular-static", ())}
        if manifest == CANONICAL_MANIFEST
        else {(renderer, shape) for renderer in RENDERERS for shape in OBSERVABILITY_SHAPES}
    )
    assert sum(len(configuration.checks) for configuration in matrix.configurations) == (
        11 if manifest == CANONICAL_MANIFEST else 29604
    )


@pytest.mark.parametrize("manifest", (CANONICAL_MANIFEST, MANIFEST))
def test_generator_configuration_emits_exact_successful_harness_evidence(
    tmp_path: Path, manifest: Path
) -> None:
    matrix = ExpectedMatrix.load(manifest)
    configuration = next(
        configuration
        for configuration in matrix.configurations
        if any(matrix.checks[reference].live for reference in configuration.checks)
    )
    outcome = ConfigurationRunner(
        matrix,
        configuration,
        REVISION,
        GeneratorAdapter(),
        tmp_path,
    ).run()
    assert all(
        check.status == ("NOT_RUN" if matrix.checks[check.id].live else "PASS")
        for check in outcome.result.checks
    )
    live_reasons = {
        check.id: check.reason for check in outcome.result.checks if matrix.checks[check.id].live
    }
    assert live_reasons
    assert set(live_reasons.values()) == {
        "live production services and browsers require LIVE=1; "
        "offline execution attempted no live check"
    }
