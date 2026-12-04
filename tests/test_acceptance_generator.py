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

CANONICAL_MANIFEST = Path(__file__).parent.parent / "acceptance" / "expected-matrix.json"
MANIFEST = Path(__file__).parent.parent / "acceptance" / "generator-matrix.json"
REVISION = "b" * 40
REQUIRED_LIFECYCLE_ARTIFACTS = {
    "scripts/compose-test.sh",
    "scripts/kubernetes-test.sh",
    "scripts/postgres/kubernetes_db_test.py",
}


@pytest.mark.parametrize("manifest", (CANONICAL_MANIFEST, MANIFEST))
def test_generator_matrix_exactly_matches_bundled_valid_configurations(manifest: Path) -> None:
    matrix = ExpectedMatrix.load(manifest)
    with (
        resources.files("d0").joinpath("data/expected-matrix.json").open(encoding="utf-8") as stream
    ):
        expected = json.load(stream)
    assert len(matrix.configurations) == len(expected["configurations"])
    assert set(expected["required_checks"]) == {
        "deterministic-generation",
        "pruning",
        "generated-tests",
        "live-compose",
        "live-kubernetes",
    }
    assert matrix.configurations
    actual: set[tuple[str, ...]] = set()
    for configuration in matrix.configurations:
        modules = {
            *configuration.selection.features,
            *configuration.selection.variant_map.values(),
        }
        actual.add(tuple(sorted(modules)))
        assert {"core/live-compose", "core/live-kubernetes"} <= set(configuration.checks)
        for name in modules:
            assert f"{name}/generated-tests" in configuration.checks
        pruning = matrix.checks[f"{configuration.id}/pruning"]
        selected_targets = {
            artifact.target
            for name in modules
            for artifact in Release.bundled().packs[name].artifacts
            if artifact.active(sorted(modules))
        }
        assertions = {assertion.path: assertion.present for assertion in pruning.assertions}
        assert assertions.keys() >= REQUIRED_LIFECYCLE_ARTIFACTS
        for path in REQUIRED_LIFECYCLE_ARTIFACTS:
            assert assertions[path] is True
            # Removing pack ownership must fail the positive assertion, not prune silently.
            assert assertions[path] == (path in selected_targets)
        for assertion in pruning.assertions:
            if (
                assertion.path.endswith(".py")
                or assertion.path == "pyproject.toml"
                or assertion.path in REQUIRED_LIFECYCLE_ARTIFACTS
            ):
                assert assertion.present == (assertion.path in selected_targets)
    assert actual == {tuple(entry["modules"]) for entry in expected["configurations"]}
    live_renderings = []
    for configuration in matrix.configurations:
        if any(matrix.checks[ref].live for ref in configuration.checks):
            renderings = {"angular-static", "angular-ssr"}
            live_renderings.append(next(iter(renderings & set(configuration.selection.features))))
    assert sorted(live_renderings) == ["angular-ssr", "angular-static"]
    assert sum(len(configuration.checks) for configuration in matrix.configurations) == 4450


@pytest.mark.parametrize("manifest", (CANONICAL_MANIFEST, MANIFEST))
def test_generator_configuration_emits_exact_successful_harness_evidence(
    tmp_path: Path, manifest: Path
) -> None:
    matrix = ExpectedMatrix.load(manifest)
    configuration = matrix.configurations[-1]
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
    assert {
        check.id: check.reason for check in outcome.result.checks if matrix.checks[check.id].live
    } == {
        "core/live-compose": "live infrastructure was not requested; set LIVE=1",
        "core/live-kubernetes": "live infrastructure was not requested; set LIVE=1",
    }
