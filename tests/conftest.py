# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Shared generator, release, acceptance, and deployment fixtures."""

import copy
import shutil
from collections.abc import Iterable
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from d0.acceptance.fixtures import FixtureAdapter
from d0.acceptance.matrix import ExpectedMatrix
from d0.acceptance.runner import ConfigurationRunner
from d0.deployment import (
    DeploymentCatalog,
    LocalOverlay,
    ProductionOverlay,
    load_catalog,
    load_overlay,
    render_helm,
)
from d0.yaml_io import dump_yaml, read_yaml

REVISION = "a" * 40
MANIFEST = Path(__file__).parent.parent / "acceptance" / "expected-matrix.json"
FIXTURES = Path(__file__).parent / "fixtures" / "deployment"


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


@pytest.fixture
def catalog() -> DeploymentCatalog:
    return load_catalog(FIXTURES / "catalog.yaml")


@pytest.fixture
def local_overlay() -> LocalOverlay:
    overlay = load_overlay(FIXTURES / "local.yaml", expected="local")
    assert isinstance(overlay, LocalOverlay)
    return overlay


@pytest.fixture
def production_overlay() -> ProductionOverlay:
    overlay = load_overlay(FIXTURES / "production.yaml", expected="production")
    assert isinstance(overlay, ProductionOverlay)
    return overlay


@pytest.fixture
def healthy_live_items(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> list[dict[str, Any]]:
    """Structured current-state evidence matching every rendered workload."""

    items: list[dict[str, Any]] = []
    for document in render_helm(catalog, production_overlay).documents():
        kind = document.get("kind")
        if kind not in {"Deployment", "StatefulSet", "Job", "CronJob"}:
            continue
        current = copy.deepcopy(document)
        metadata = current["metadata"]
        metadata["generation"] = 1
        spec = current["spec"]
        if kind in {"Deployment", "StatefulSet"}:
            replicas = spec["replicas"]
            current["status"] = {
                "readyReplicas": replicas,
                "availableReplicas": replicas,
                "updatedReplicas": replicas,
                "observedGeneration": 1,
                "conditions": [{"type": "Available", "status": "True"}],
            }
            if kind == "StatefulSet":
                current["status"].update(
                    {
                        "currentReplicas": replicas,
                        "currentRevision": "current",
                        "updateRevision": "current",
                    }
                )
            for index in range(replicas):
                items.append(_healthy_service_pod(document, index))
        elif kind == "Job":
            current["status"] = {"succeeded": 1, "active": 0, "failed": 0}
            items.append(_successful_initialization_pod(document))
        else:
            current["status"] = {}
        items.append(current)
    return items


def _healthy_service_pod(document: dict[str, Any], index: int) -> dict[str, Any]:
    template = copy.deepcopy(document["spec"]["template"])
    kind = document["kind"]
    name = document["metadata"]["name"]
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            **template["metadata"],
            "name": f"{name}-pod-{index}",
            "namespace": document["metadata"]["namespace"],
            "ownerReferences": [
                {
                    "kind": "ReplicaSet" if kind == "Deployment" else "StatefulSet",
                    "name": f"{name}-rs" if kind == "Deployment" else name,
                }
            ],
        },
        "spec": template["spec"],
        "status": _running_pod_status(template["spec"]),
    }
    return pod


def _successful_initialization_pod(document: dict[str, Any]) -> dict[str, Any]:
    template = copy.deepcopy(document["spec"]["template"])
    name = document["metadata"]["name"]
    spec = template["spec"]
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            **template["metadata"],
            "name": f"{name}-pod",
            "namespace": document["metadata"]["namespace"],
            "ownerReferences": [{"kind": "Job", "name": name}],
        },
        "spec": spec,
        "status": {
            "phase": "Succeeded",
            "initContainerStatuses": [
                {
                    "name": container["name"],
                    "state": {"terminated": {"exitCode": 0}},
                }
                for container in spec.get("initContainers", [])
            ],
            "containerStatuses": [
                {
                    "name": container["name"],
                    "ready": False,
                    "state": {"terminated": {"exitCode": 0}},
                }
                for container in spec["containers"]
            ],
        },
    }


def _running_pod_status(spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "phase": "Running",
        "conditions": [{"type": "Ready", "status": "True"}],
        "initContainerStatuses": [
            {
                "name": container["name"],
                "state": {"terminated": {"exitCode": 0}},
            }
            for container in spec.get("initContainers", [])
        ],
        "containerStatuses": [
            {
                "name": container["name"],
                "ready": True,
                "state": {"running": {"startedAt": "2026-01-01T00:00:00Z"}},
            }
            for container in spec["containers"]
        ],
    }
