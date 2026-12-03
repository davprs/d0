# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared generator, release, and acceptance fixtures."""

import shutil
from collections.abc import Iterable
from importlib import resources
from pathlib import Path

import pytest

from d0.acceptance.fixtures import FixtureAdapter
from d0.acceptance.matrix import ExpectedMatrix
from d0.acceptance.runner import ConfigurationRunner
from d0.yaml_io import dump_yaml, read_yaml

REVISION = "a" * 40
MANIFEST = Path(__file__).parent.parent / "acceptance" / "expected-matrix.json"


def tracked_tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
    }


def write_profile(path: Path, modules: Iterable[str], *, name: str = "sample") -> Path:
    path.write_text(
        dump_yaml(
            {
                "schema_version": 1,
                "project": {"name": name},
                "modules": list(modules),
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def bundled_release_copy(tmp_path: Path) -> Path:
    destination = tmp_path / "release"
    data = resources.files("d0").joinpath("data")
    with resources.as_file(data) as source:
        shutil.copytree(source, destination)
    return destination


def update_yaml(path: Path, update: object) -> None:
    data = read_yaml(path, label="test fixture")
    assert callable(update)
    update(data)
    path.write_text(dump_yaml(data), encoding="utf-8")


@pytest.fixture
def matrix() -> ExpectedMatrix:
    return ExpectedMatrix.load(MANIFEST)


@pytest.fixture
def successful_results(tmp_path: Path, matrix: ExpectedMatrix) -> tuple[Path, list[Path]]:
    output = tmp_path / "acceptance"
    paths: list[Path] = []
    for configuration in matrix.configurations:
        outcome = ConfigurationRunner(
            matrix, configuration, REVISION, FixtureAdapter(), output
        ).run()
        assert all(check.status != "FAIL" for check in outcome.result.checks)
        paths.append(outcome.result_path)
    return output, paths
