# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Declarative, module-owned deployment contributions.

The catalog contains no application modules. Feature modules contribute entries through
:class:`DeploymentCatalog`; selecting modules only prunes inactive contributions and their
inactive dependency edges.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9](?:[-a-z0-9]{0,48}[a-z0-9])?$"),
]
SecretAlias = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9](?:[-a-z0-9]{0,48}[a-z0-9])?$"),
]


class CatalogModel(BaseModel):
    """Strict immutable catalog input."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ServiceKind(StrEnum):
    STATELESS = "stateless"
    STATEFUL = "stateful"


class Exposure(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    MANAGEMENT = "management"


class RolloutStrategy(StrEnum):
    ROLLING = "RollingUpdate"
    RECREATE = "Recreate"


class Probe(CatalogModel):
    """A process-appropriate executable health probe."""

    test: tuple[str, ...] = Field(min_length=1)
    interval_seconds: int = Field(default=10, ge=1, le=3600)
    timeout_seconds: int = Field(default=5, ge=1, le=300)
    retries: int = Field(default=5, ge=1, le=100)
    start_period_seconds: int = Field(default=0, ge=0, le=3600)

    @model_validator(mode="after")
    def command_has_no_shell_placeholder(self) -> Self:
        if any(not argument for argument in self.test):
            raise ValueError("health probe arguments must not be empty")
        return self


class HealthCheck(CatalogModel):
    startup: Probe
    readiness: Probe
    liveness: Probe


def probe_command(test: tuple[str, ...]) -> list[str]:
    """Normalize Compose and Kubernetes exec probes without losing shell semantics."""

    command = list(test)
    if command and command[0] in {"CMD", "CMD-SHELL"}:
        command = command[1:]
    if test and test[0] == "CMD-SHELL":
        command = ["/bin/sh", "-c", " ".join(command)]
    return command


class ResourceSpec(CatalogModel):
    cpu: str = Field(pattern=r"^(?:[0-9]+(?:\.[0-9]+)?|[0-9]+m)$")
    memory: str = Field(pattern=r"^[0-9]+(?:Ki|Mi|Gi|Ti)?$")

    @model_validator(mode="after")
    def positive_quantities(self) -> Self:
        if quantity_value(self.cpu) <= 0 or quantity_value(self.memory, memory=True) <= 0:
            raise ValueError("resource quantities must be positive")
        return self


class ResourceRequirements(CatalogModel):
    requests: ResourceSpec
    limits: ResourceSpec

    @model_validator(mode="after")
    def limits_cover_requests(self) -> Self:
        if quantity_value(self.limits.cpu) < quantity_value(self.requests.cpu):
            raise ValueError("CPU limit must be at least the request")
        if quantity_value(self.limits.memory, memory=True) < quantity_value(
            self.requests.memory, memory=True
        ):
            raise ValueError("memory limit must be at least the request")
        return self


class Dependencies(CatalogModel):
    services: tuple[Identifier, ...] = ()
    jobs: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def unique_dependencies(self) -> Self:
        if len(set(self.services)) != len(self.services) or len(set(self.jobs)) != len(self.jobs):
            raise ValueError("dependencies must be unique")
        return self


class VolumeMount(CatalogModel):
    name: Identifier
    path: str = Field(pattern=r"^/[A-Za-z0-9._/-]+$")
    read_only: bool = False


class Volume(CatalogModel):
    module: Identifier
    owner: Identifier
    retained: bool = True
    access_mode: Literal["ReadWriteOnce", "ReadWriteMany"] = "ReadWriteOnce"
    purpose: str = Field(min_length=1, max_length=200)


class Network(CatalogModel):
    module: Identifier = "core"
    internal: bool = True
    control_plane_access: bool = False

    @model_validator(mode="after")
    def control_plane_access_is_internal_only(self) -> Self:
        if self.control_plane_access and not self.internal:
            raise ValueError("control-plane access is meaningful only on internal networks")
        return self


class Execution(CatalogModel):
    """Target-independent container execution shared by services and jobs."""

    command: tuple[str, ...] | None = None
    volume_mounts: tuple[VolumeMount, ...] = ()
    user_id: int = Field(default=1000, ge=1, le=65534)
    group_id: int = Field(default=1000, ge=1, le=65534)
    read_only_root: bool = True

    @model_validator(mode="after")
    def executable_and_mounts_are_unambiguous(self) -> Self:
        if self.command is not None and (
            not self.command or any(not argument for argument in self.command)
        ):
            raise ValueError("container commands must have nonempty arguments")
        mounts = [mount.name for mount in self.volume_mounts]
        if len(set(mounts)) != len(mounts):
            raise ValueError("container volume mounts must be unique")
        return self


class Service(Execution):
    """A long-running service and its target-independent semantics."""

    module: Identifier
    kind: ServiceKind = ServiceKind.STATELESS
    port: int | None = Field(default=None, ge=1, le=65535)
    dependencies: Dependencies = Dependencies()
    health: HealthCheck
    networks: tuple[Identifier, ...] = ("backend",)
    exposure: Exposure = Exposure.INTERNAL
    scalable: bool = True
    singleton: bool = False
    rollout: RolloutStrategy = RolloutStrategy.ROLLING
    config_refs: tuple[str, ...] = ()
    secret_refs: tuple[SecretAlias, ...] = ()
    stop_grace_seconds: int = Field(default=30, ge=1, le=3600)

    @model_validator(mode="after")
    def service_invariants(self) -> Self:
        if self.kind is ServiceKind.STATEFUL and (self.scalable or not self.singleton):
            raise ValueError("stateful services must be non-scalable singletons")
        if self.singleton and self.scalable:
            raise ValueError("singleton services cannot be scalable")
        if self.exposure is not Exposure.INTERNAL and self.port is None:
            raise ValueError("public and management services require a container port")
        if not self.networks or len(set(self.networks)) != len(self.networks):
            raise ValueError("service networks must be nonempty and unique")
        if len(set(self.config_refs)) != len(self.config_refs) or len(set(self.secret_refs)) != len(
            self.secret_refs
        ):
            raise ValueError("service configuration and secret references must be unique")
        return self

    @property
    def effective_rollout(self) -> RolloutStrategy:
        """Singleton deployments must never run old and new replicas together."""

        if self.singleton:
            return RolloutStrategy.RECREATE
        return self.rollout


class InitializationJob(Execution):
    module: Identifier
    dependencies: Dependencies = Dependencies()
    idempotent: bool = True
    max_attempts: int = Field(default=3, ge=1, le=20)
    backoff_seconds: int = Field(default=5, ge=1, le=3600)
    timeout_seconds: int = Field(default=900, ge=1, le=86400)
    config_refs: tuple[str, ...] = ()
    secret_refs: tuple[SecretAlias, ...] = ()
    networks: tuple[Identifier, ...] = ("backend",)

    @model_validator(mode="after")
    def initialization_must_be_repeatable(self) -> Self:
        if not self.idempotent:
            raise ValueError("initialization jobs must be idempotent")
        return self


class OperationalJob(Execution):
    """A scheduled job independent of any application scheduler."""

    module: Identifier
    dependencies: Dependencies = Dependencies()
    config_refs: tuple[str, ...] = ()
    secret_refs: tuple[SecretAlias, ...] = ()
    networks: tuple[Identifier, ...] = ("backend",)
    retention: bool = False


class ReplicaConstraint(CatalogModel):
    """A module-owned exact replica requirement for an active service."""

    module: Identifier
    service: Identifier
    replicas: int = Field(ge=0, le=100)
    reason: str = Field(min_length=1, max_length=240)


@dataclass(frozen=True)
class CatalogView:
    """The active, deterministically ordered subset of a catalog."""

    services: dict[str, Service]
    volumes: dict[str, Volume]
    jobs: dict[str, InitializationJob]
    operational_jobs: dict[str, OperationalJob]
    networks: dict[str, Network]
    replica_constraints: dict[str, ReplicaConstraint]

    @property
    def images(self) -> tuple[str, ...]:
        return (*self.services, *self.jobs, *self.operational_jobs)

    @property
    def retained_volumes(self) -> dict[str, Volume]:
        return {name: volume for name, volume in self.volumes.items() if volume.retained}

    @property
    def secret_refs(self) -> frozenset[str]:
        entries: tuple[Service | InitializationJob | OperationalJob, ...] = (
            *self.services.values(),
            *self.jobs.values(),
            *self.operational_jobs.values(),
        )
        return frozenset(ref for entry in entries for ref in entry.secret_refs)

    @property
    def config_refs(self) -> frozenset[str]:
        entries: tuple[Service | InitializationJob | OperationalJob, ...] = (
            *self.services.values(),
            *self.jobs.values(),
            *self.operational_jobs.values(),
        )
        return frozenset(ref for entry in entries for ref in entry.config_refs)


class DeploymentCatalog(CatalogModel):
    """Merged module contributions consumed by both deployment renderers."""

    services: dict[Identifier, Service] = {}
    volumes: dict[Identifier, Volume] = {}
    jobs: dict[Identifier, InitializationJob] = {}
    operational_jobs: dict[Identifier, OperationalJob] = {}
    networks: dict[Identifier, Network] = {"backend": Network()}
    replica_constraints: dict[Identifier, ReplicaConstraint] = {}

    @model_validator(mode="after")
    def catalog_invariants(self) -> Self:
        errors = self.structural_errors()
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def structural_errors(self) -> list[str]:
        errors: list[str] = []
        for name, service in self.services.items():
            for dependency in service.dependencies.services:
                if dependency not in self.services:
                    errors.append(f"service {name}: unknown service dependency {dependency}")
            for dependency in service.dependencies.jobs:
                if dependency not in self.jobs:
                    errors.append(f"service {name}: unknown initialization job {dependency}")
            for mount in service.volume_mounts:
                volume = self.volumes.get(mount.name)
                if volume is None:
                    errors.append(f"service {name}: unknown volume {mount.name}")
                elif volume.owner != name:
                    errors.append(f"service {name}: volume {mount.name} has another owner")
            for network in service.networks:
                if network not in self.networks:
                    errors.append(f"service {name}: unknown network {network}")
        for name, volume in self.volumes.items():
            owner = self.services.get(volume.owner)
            if owner is None:
                errors.append(f"volume {name}: unknown owner {volume.owner}")
            elif owner.module != volume.module:
                errors.append(f"volume {name}: owner and volume modules differ")
        job_entries: tuple[tuple[str, InitializationJob | OperationalJob], ...] = (
            *self.jobs.items(),
            *self.operational_jobs.items(),
        )
        for name, job in job_entries:
            for dependency in job.dependencies.services:
                if dependency not in self.services:
                    errors.append(f"job {name}: unknown service dependency {dependency}")
            for dependency in job.dependencies.jobs:
                if dependency not in self.jobs:
                    errors.append(f"job {name}: unknown initialization job {dependency}")
            for network in job.networks:
                if network not in self.networks:
                    errors.append(f"job {name}: unknown network {network}")
            for mount in job.volume_mounts:
                volume = self.volumes.get(mount.name)
                if volume is None:
                    errors.append(f"job {name}: unknown volume {mount.name}")
                elif volume.module != job.module:
                    errors.append(f"job {name}: volume {mount.name} has another module owner")
        for name, constraint in self.replica_constraints.items():
            if constraint.service not in self.services:
                errors.append(f"replica constraint {name}: unknown service {constraint.service}")
        return errors

    @classmethod
    def merge(cls, *contributions: DeploymentCatalog) -> DeploymentCatalog:
        """Merge contributions without silently replacing another module's entry."""

        sections = (
            "services",
            "volumes",
            "jobs",
            "operational_jobs",
            "networks",
            "replica_constraints",
        )
        merged: dict[str, dict[str, Any]] = {section: {} for section in sections}
        for contribution in contributions:
            for section in sections:
                target = merged[section]
                for name, entry in getattr(contribution, section).items():
                    if name in target and target[name] != entry:
                        raise ValueError(f"conflicting deployment contribution: {section}.{name}")
                    target[name] = entry
        return cls.model_validate(merged)

    def select(self, modules: frozenset[str] | set[str]) -> CatalogView:
        """Select active modules and prune dependency edges to inactive entries."""

        active_modules = {"core", *modules}

        def active(module: str) -> bool:
            return module in active_modules

        services = {
            name: service
            for name, service in sorted(self.services.items())
            if active(service.module)
        }
        jobs = {name: job for name, job in sorted(self.jobs.items()) if active(job.module)}
        operational_jobs = {
            name: job for name, job in sorted(self.operational_jobs.items()) if active(job.module)
        }

        def dependencies(value: Dependencies) -> Dependencies:
            return Dependencies(
                services=tuple(name for name in value.services if name in services),
                jobs=tuple(name for name in value.jobs if name in jobs),
            )

        services = {
            name: service.model_copy(update={"dependencies": dependencies(service.dependencies)})
            for name, service in services.items()
        }
        jobs = {
            name: job.model_copy(update={"dependencies": dependencies(job.dependencies)})
            for name, job in jobs.items()
        }
        operational_jobs = {
            name: job.model_copy(update={"dependencies": dependencies(job.dependencies)})
            for name, job in operational_jobs.items()
        }
        volumes = {
            name: volume
            for name, volume in sorted(self.volumes.items())
            if active(volume.module) and volume.owner in services
        }
        networks = {
            name: network
            for name, network in sorted(self.networks.items())
            if active(network.module)
        }
        replica_constraints = {
            name: constraint
            for name, constraint in sorted(self.replica_constraints.items())
            if active(constraint.module) and constraint.service in services
        }
        view = CatalogView(services, volumes, jobs, operational_jobs, networks, replica_constraints)
        errors = _dependency_cycles(view)
        if errors:
            raise ValueError("; ".join(errors))
        return view


def _dependency_cycles(view: CatalogView) -> list[str]:
    graph: dict[str, tuple[str, ...]] = {}
    for name, service in view.services.items():
        graph[f"service:{name}"] = tuple(
            [f"service:{dep}" for dep in service.dependencies.services]
            + [f"job:{dep}" for dep in service.dependencies.jobs]
        )
    job_entries: tuple[tuple[str, InitializationJob | OperationalJob], ...] = (
        *view.jobs.items(),
        *view.operational_jobs.items(),
    )
    for name, job in job_entries:
        kind = "job" if name in view.jobs else "operational-job"
        graph[f"{kind}:{name}"] = tuple(
            [f"service:{dep}" for dep in job.dependencies.services]
            + [f"job:{dep}" for dep in job.dependencies.jobs]
        )
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for dependency in graph.get(node, ()):
            if visit(dependency):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    return [f"dependency cycle includes {node}" for node in graph if visit(node)]


def canonical_quantity(value: str, *, memory: bool = False) -> str:
    """Convert CPU to cores and memory to bytes for cross-target comparison."""

    number = format(quantity_value(value, memory=memory), "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return number


def quantity_value(value: str, *, memory: bool = False) -> Decimal:
    """Return a comparable CPU or byte quantity without accepting unbounded values."""

    try:
        if memory:
            suffixes = {
                "Ki": Decimal(1024),
                "Mi": Decimal(1024) ** 2,
                "Gi": Decimal(1024) ** 3,
                "Ti": Decimal(1024) ** 4,
            }
            for suffix, multiplier in suffixes.items():
                if value.endswith(suffix):
                    return Decimal(value[: -len(suffix)]) * multiplier
            return Decimal(value)
        if value.endswith("m"):
            return Decimal(value[:-1]) / 1000
        return Decimal(value)
    except InvalidOperation as error:
        raise ValueError("invalid finite resource quantity") from error
