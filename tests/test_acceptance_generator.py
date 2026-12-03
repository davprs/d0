# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""The real generator fixture packs execute through the shared acceptance harness."""

import json
from importlib import resources
from pathlib import Path

from d0.acceptance.generator import GeneratorAdapter
from d0.acceptance.matrix import ExpectedMatrix
from d0.acceptance.runner import ConfigurationRunner
from d0.catalog import Release

MANIFEST = Path(__file__).parent.parent / "acceptance" / "generator-matrix.json"
REVISION = "b" * 40


def test_generator_matrix_exactly_matches_bundled_valid_configurations() -> None:
    matrix = ExpectedMatrix.load(MANIFEST)
    with (
        resources.files("d0").joinpath("data/expected-matrix.json").open(encoding="utf-8") as stream
    ):
        expected = json.load(stream)
    assert len(matrix.configurations) == len(expected["configurations"])
    assert matrix.configurations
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
        selected_targets = {
            artifact.target
            for name in modules
            for artifact in Release.bundled().packs[name].artifacts
        }
        for assertion in pruning.assertions:
            if assertion.path.endswith(".py") or assertion.path == "pyproject.toml":
                assert assertion.present == (assertion.path in selected_targets)
    assert actual == {tuple(entry["modules"]) for entry in expected["configurations"]}


def test_generator_configuration_emits_exact_successful_harness_evidence(
    tmp_path: Path,
) -> None:
    matrix = ExpectedMatrix.load(MANIFEST)
    configuration = matrix.configurations[-1]
    outcome = ConfigurationRunner(
        matrix,
        configuration,
        REVISION,
        GeneratorAdapter(),
        tmp_path,
    ).run()
    assert all(check.status == "PASS" for check in outcome.result.checks)
