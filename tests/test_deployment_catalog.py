# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Module contribution ownership, merge, pruning, and dependency tests."""

import pytest
from pydantic import ValidationError

from d0.deployment import (
    Dependencies,
    DeploymentCatalog,
    InitializationJob,
    ReplicaConstraint,
    Service,
)


def test_conflicting_module_contributions_are_not_silently_replaced(
    catalog: DeploymentCatalog,
) -> None:
    replacement = catalog.services["api"].model_copy(update={"port": 9999})
    services = catalog.services.copy()
    services["api"] = replacement
    contribution = catalog.model_copy(update={"services": services})
    with pytest.raises(ValueError, match=r"conflicting deployment contribution: services\.api"):
        DeploymentCatalog.merge(catalog, contribution)


def test_identical_contributions_can_be_merged_deterministically(
    catalog: DeploymentCatalog,
) -> None:
    merged = DeploymentCatalog.merge(catalog, catalog)
    assert merged == catalog


def test_unknown_dependency_and_volume_owner_fail_catalog_validation(
    catalog: DeploymentCatalog,
) -> None:
    api = catalog.services["api"].model_copy(
        update={"dependencies": Dependencies(services=("missing",))}
    )
    with pytest.raises(ValidationError, match="unknown service dependency"):
        DeploymentCatalog(services={"api": api}, networks=catalog.networks)


def test_active_dependency_cycles_fail_before_rendering(catalog: DeploymentCatalog) -> None:
    api = catalog.services["api"].model_copy(
        update={
            "dependencies": Dependencies(
                services=("database", "edge"), jobs=("initialize-database",)
            )
        }
    )
    services = catalog.services.copy()
    services["api"] = api
    cyclic = catalog.model_copy(update={"services": services})
    with pytest.raises(ValueError, match="dependency cycle"):
        cyclic.select(frozenset({"scheduling", "management"}))


def test_inactive_module_dependency_is_pruned_but_active_dependency_is_retained(
    catalog: DeploymentCatalog,
) -> None:
    optional_job = InitializationJob(module="optional")
    api = catalog.services["api"].model_copy(
        update={
            "dependencies": Dependencies(
                services=("database",), jobs=("initialize-database", "optional-initialization")
            )
        }
    )
    services = catalog.services.copy()
    services["api"] = api
    jobs = catalog.jobs.copy()
    jobs["optional-initialization"] = optional_job
    extended = catalog.model_copy(update={"services": services, "jobs": jobs})
    core = extended.select(frozenset())
    assert core.services["api"].dependencies.jobs == ("initialize-database",)
    assert "optional-initialization" not in core.jobs
    optional = extended.select(frozenset({"optional"}))
    assert optional.services["api"].dependencies.jobs == (
        "initialize-database",
        "optional-initialization",
    )
    assert optional.jobs["optional-initialization"].module == "optional"


def test_replica_constraints_are_module_owned_and_pruned(catalog: DeploymentCatalog) -> None:
    constraint = ReplicaConstraint(
        module="telemetry",
        service="api",
        replicas=1,
        reason="Telemetry requires one API replica",
    )
    extended = catalog.model_copy(update={"replica_constraints": {"telemetry-api": constraint}})
    assert extended.select(frozenset()).replica_constraints == {}
    assert extended.select(frozenset({"telemetry"})).replica_constraints == {
        "telemetry-api": constraint
    }

    with pytest.raises(ValidationError, match="replica constraint telemetry-api: unknown service"):
        DeploymentCatalog(replica_constraints={"telemetry-api": constraint})


def test_stateful_service_cannot_be_scalable() -> None:
    service = catalog_service()
    with pytest.raises(ValidationError, match="stateful services must be non-scalable singletons"):
        Service.model_validate({**service.model_dump(mode="json"), "kind": "stateful"})


def catalog_service() -> Service:
    return Service(
        module="core",
        health={
            "startup": {"test": ["CMD", "true"]},
            "readiness": {"test": ["CMD", "true"]},
            "liveness": {"test": ["CMD", "true"]},
        },
    )
