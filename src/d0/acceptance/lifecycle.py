# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Parallel-safe, ownership-checked Compose and Kubernetes lifecycles."""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, cast

from d0.acceptance.canonical import write_json
from d0.acceptance.redaction import Redactor

_OWNED = "d0.dev/acceptance-owned"
_RUN = "d0.dev/acceptance-run"
_PROJECT = "d0.dev/acceptance-project"


class InfrastructureError(RuntimeError):
    """A retryable infrastructure operation failed, not an acceptance assertion."""


class OwnershipError(RuntimeError):
    """Refuse to mutate a resource not conclusively owned by this harness run."""


def retry_infrastructure[T](operation: Callable[[], T], attempts: int = 2) -> T:
    """Retry only infrastructure errors, with a hard bound of three total attempts."""
    if not 1 <= attempts <= 3:
        raise ValueError("infrastructure attempts must be between 1 and 3")
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except InfrastructureError:
            if attempt == attempts:
                raise
    raise AssertionError("unreachable retry state")


ResourceKind = Literal["container", "network", "volume"]


@dataclass(frozen=True)
class Resource:
    identity: str
    labels: Mapping[str, str]
    kind: ResourceKind
    volumes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ComposeDefinitions:
    services: tuple[str, ...]
    networks: tuple[str, ...]
    volumes: tuple[str, ...]
    container_names: tuple[str, ...]
    network_names: tuple[str, ...]
    volume_names: tuple[str, ...]
    external: tuple[str, ...]


class ComposeBackend(Protocol):
    def containers(self, project: str) -> Sequence[Resource]: ...

    def networks(self, project: str) -> Sequence[Resource]: ...

    def volumes(self, project: str) -> Sequence[Resource]: ...

    def named_resources(self, kind: ResourceKind, names: Sequence[str]) -> Sequence[Resource]: ...

    def definitions(self, project: str, files: Sequence[Path], cwd: Path) -> ComposeDefinitions: ...

    def up(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> None: ...

    def down(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> None: ...

    def logs(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> str: ...


def _configured_names(resources: Mapping[str, object], project: str) -> tuple[str, ...]:
    names = []
    for name, value in resources.items():
        definition = cast(dict[str, object], value or {})
        names.append(cast(str, definition.get("name") or f"{project}_{name}"))
    return tuple(sorted(names))


def _resource_from_inspect(kind: ResourceKind, identity: str, value: object) -> Resource:
    item = cast(dict[str, object], value)
    if kind == "container":
        config = cast(dict[str, object], item.get("Config") or {})
        labels = cast(dict[str, str], config.get("Labels") or {})
        mounts = cast(list[dict[str, object]], item.get("Mounts") or [])
        volumes = tuple(
            sorted(
                cast(str, mount["Name"])
                for mount in mounts
                if mount.get("Type") == "volume" and mount.get("Name")
            )
        )
    else:
        labels = cast(dict[str, str], item.get("Labels") or {})
        volumes = ()
    name = cast(str, item.get("Name") or item.get("Id") or identity).lstrip("/")
    return Resource(identity=name, labels=labels, kind=kind, volumes=volumes)


class DockerCli:
    """Docker CLI adapter; compose files remain application-owned."""

    def _run(self, command: Sequence[str], cwd: Path | None = None) -> str:
        completed = subprocess.run(  # noqa: S603 - fixed executable, argument vector, no shell
            list(command),
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
        if completed.returncode:
            raise InfrastructureError(
                f"infrastructure command exited {completed.returncode}: {completed.stderr.strip()}"
            )
        return completed.stdout

    def containers(self, project: str) -> Sequence[Resource]:
        output = self._run(
            [
                "docker",
                "ps",
                "--all",
                "--quiet",
                "--filter",
                f"label=com.docker.compose.project={project}",
            ]
        )
        containers: list[Resource] = []
        for identity in output.splitlines():
            raw = json.loads(self._run(["docker", "inspect", identity]))
            containers.append(_resource_from_inspect("container", identity, raw[0]))
        return containers

    def networks(self, project: str) -> Sequence[Resource]:
        return self._resources("network", project)

    def volumes(self, project: str) -> Sequence[Resource]:
        return self._resources("volume", project)

    def _resources(self, kind: Literal["network", "volume"], project: str) -> Sequence[Resource]:
        output = self._run(
            [
                "docker",
                kind,
                "ls",
                "--quiet",
                "--filter",
                f"label=com.docker.compose.project={project}",
            ]
        )
        identities = output.splitlines()
        if not identities:
            return []
        raw = json.loads(self._run(["docker", kind, "inspect", *identities]))
        return [
            _resource_from_inspect(kind, identity, item)
            for identity, item in zip(identities, raw, strict=True)
        ]

    def named_resources(self, kind: ResourceKind, names: Sequence[str]) -> Sequence[Resource]:
        executable = "container" if kind == "container" else kind
        resources: list[Resource] = []
        for name in names:
            completed = subprocess.run(  # noqa: S603 - fixed executable, no shell
                ["docker", executable, "inspect", name],  # noqa: S607 - fixed Docker executable
                capture_output=True,
                text=True,
                check=False,
                shell=False,
            )
            if completed.returncode:
                reason = completed.stderr.lower()
                if "no such" in reason or "not found" in reason:
                    continue
                raise InfrastructureError(
                    f"cannot inspect Compose {kind} name {name}: {completed.stderr.strip()}"
                )
            raw = json.loads(completed.stdout)
            resources.append(_resource_from_inspect(kind, name, raw[0]))
        return resources

    def definitions(self, project: str, files: Sequence[Path], cwd: Path) -> ComposeDefinitions:
        command = [
            "docker",
            "compose",
            "--project-name",
            project,
            *_file_arguments(files),
            "config",
            "--format",
            "json",
        ]
        document = json.loads(self._run(command, cwd))
        networks = cast(dict[str, object], document.get("networks") or {"default": {}})
        volumes = cast(dict[str, object], document.get("volumes") or {})
        services = cast(dict[str, object], document["services"])
        external = []
        for kind, resources in (("network", networks), ("volume", volumes)):
            for name, definition in resources.items():
                if isinstance(definition, dict) and definition.get("external"):
                    external.append(f"{kind}/{name}")
        container_names = []
        for name, value in services.items():
            service = cast(dict[str, object], value)
            if service.get("container_name"):
                container_names.append(cast(str, service["container_name"]))
                continue
            deploy = cast(dict[str, object], service.get("deploy") or {})
            count = cast(int, service.get("scale") or deploy.get("replicas") or 1)
            container_names.extend(f"{project}-{name}-{index}" for index in range(1, count + 1))
        return ComposeDefinitions(
            services=tuple(sorted(services)),
            networks=tuple(sorted(networks)),
            volumes=tuple(sorted(volumes)),
            container_names=tuple(sorted(container_names)),
            network_names=_configured_names(networks, project),
            volume_names=_configured_names(volumes, project),
            external=tuple(sorted(external)),
        )

    def up(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> None:
        self._run(
            [
                "docker",
                "compose",
                "--project-name",
                project,
                *_file_arguments(files),
                "--file",
                str(override),
                "up",
                "--detach",
                "--wait",
            ],
            cwd,
        )

    def down(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> None:
        self._run(
            [
                "docker",
                "compose",
                "--project-name",
                project,
                *_file_arguments(files),
                "--file",
                str(override),
                "down",
                "--volumes",
                "--remove-orphans",
            ],
            cwd,
        )

    def logs(self, project: str, files: Sequence[Path], override: Path, cwd: Path) -> str:
        return self._run(
            [
                "docker",
                "compose",
                "--project-name",
                project,
                *_file_arguments(files),
                "--file",
                str(override),
                "logs",
                "--no-color",
            ],
            cwd,
        )


class ComposeLifecycle:
    """Own one unique Compose project and inject ownership labels into every service."""

    def __init__(
        self,
        backend: ComposeBackend,
        files: Sequence[Path],
        cwd: Path,
        evidence_dir: Path,
        configuration_id: str,
        *,
        run_id: str | None = None,
        redactor: Redactor | None = None,
        infrastructure_attempts: int = 2,
    ) -> None:
        self._backend = backend
        self._files = tuple(files)
        self._cwd = cwd
        self._evidence_dir = evidence_dir
        self._run_id = _safe_name(run_id or uuid.uuid4().hex[:16])
        self.project = f"d0-a-{self._run_id}-{configuration_id.removeprefix('cfg-')[:10]}"
        self._override = evidence_dir / "compose-harness-override.json"
        self._redactor = redactor or Redactor.from_environment()
        self._attempts = infrastructure_attempts
        self._definitions: ComposeDefinitions | None = None
        self._started = False

    @property
    def _labels(self) -> dict[str, str]:
        return {_OWNED: "true", _RUN: self._run_id, _PROJECT: self.project}

    def start(self) -> None:
        definitions = self._backend.definitions(self.project, self._files, self._cwd)
        self._definitions = definitions
        if definitions.external:
            raise OwnershipError(
                f"refusing external Compose resources: {', '.join(definitions.external)}"
            )
        if not definitions.services:
            raise InfrastructureError("Compose project has no services")
        if self._project_resources():
            raise OwnershipError(
                f"refusing to adopt existing Compose project or resource name {self.project}"
            )
        write_json(
            self._override,
            {
                "services": {name: {"labels": self._labels} for name in definitions.services},
                "networks": {name: {"labels": self._labels} for name in definitions.networks},
                "volumes": {name: {"labels": self._labels} for name in definitions.volumes},
            },
        )
        try:
            retry_infrastructure(
                lambda: self._backend.up(self.project, self._files, self._override, self._cwd),
                self._attempts,
            )
            self._started = True
            self._require_owned(self._project_resources(), require_containers=True)
        except (InfrastructureError, OwnershipError):
            try:
                resources = self._project_resources()
            except InfrastructureError:
                resources = ()
            self._require_owned(resources, require_containers=False)
            self._started = self._started or bool(resources)
            if self._started:
                self.preserve_evidence()
                with contextlib.suppress(InfrastructureError, OwnershipError):
                    self.cleanup()
            raise

    def preserve_evidence(self) -> None:
        if not self._override.exists():
            return
        self._require_owned(self._project_resources(), require_containers=False)
        try:
            logs = self._backend.logs(self.project, self._files, self._override, self._cwd)
        except InfrastructureError as error:
            logs = f"could not collect Compose logs: {error}\n"
        self._redactor.write_text(self._evidence_dir / "compose.log", logs)

    def cleanup(self) -> None:
        if not self._started:
            return
        self._require_owned(self._project_resources(), require_containers=False)
        self._backend.down(self.project, self._files, self._override, self._cwd)
        self._started = False

    def _project_resources(self) -> tuple[Resource, ...]:
        if self._definitions is None:
            return ()
        discovered = [
            *self._backend.containers(self.project),
            *self._backend.networks(self.project),
            *self._backend.volumes(self.project),
        ]
        for kind, names in (
            ("container", self._definitions.container_names),
            ("network", self._definitions.network_names),
            ("volume", self._definitions.volume_names),
        ):
            discovered.extend(self._backend.named_resources(cast(ResourceKind, kind), names))
        unique = {(resource.kind, resource.identity): resource for resource in discovered}
        return tuple(unique[key] for key in sorted(unique))

    def _require_owned(self, resources: Sequence[Resource], require_containers: bool) -> None:
        if self._definitions is None:
            raise OwnershipError("Compose definitions are unavailable")
        containers = [resource for resource in resources if resource.kind == "container"]
        if require_containers and not containers:
            raise OwnershipError(f"Compose project {self.project} has no owned containers")
        for container in containers:
            self._require_labels(container)
        mounted_volumes = {name for container in containers for name in container.volumes}
        for resource in resources:
            if resource.kind == "container":
                continue
            anonymous = (
                resource.kind == "volume"
                and resource.identity not in self._definitions.volume_names
            )
            if anonymous:
                if resource.identity not in mounted_volumes:
                    raise OwnershipError(
                        f"refusing unattached or foreign anonymous volume {resource.identity} "
                        f"in Compose project {self.project}"
                    )
                continue
            self._require_labels(resource)

    def _require_labels(self, resource: Resource) -> None:
        if any(resource.labels.get(key) != value for key, value in self._labels.items()):
            raise OwnershipError(
                f"refusing user-owned or foreign resource {resource.identity} "
                f"in Compose project {self.project}"
            )


class KubernetesBackend(Protocol):
    def namespace_labels(self, namespace: str) -> Mapping[str, str] | None: ...

    def create_namespace(self, namespace: str, labels: Mapping[str, str]) -> None: ...

    def delete_namespace(self, namespace: str) -> None: ...

    def evidence(self, namespace: str) -> Mapping[str, str]: ...


class KubernetesCli:
    """kubectl adapter which never fetches Secret contents."""

    def _run(self, command: Sequence[str], missing_ok: bool = False) -> str | None:
        completed = subprocess.run(  # noqa: S603 - fixed executable, argument vector, no shell
            list(command), capture_output=True, text=True, check=False, shell=False
        )
        if completed.returncode:
            if missing_ok and "notfound" in completed.stderr.lower().replace(" ", ""):
                return None
            raise InfrastructureError(
                f"infrastructure command exited {completed.returncode}: {completed.stderr.strip()}"
            )
        return completed.stdout

    def namespace_labels(self, namespace: str) -> Mapping[str, str] | None:
        output = self._run(
            ["kubectl", "get", "namespace", namespace, "--output", "json"], missing_ok=True
        )
        if output is None:
            return None
        document = json.loads(output)
        return cast(dict[str, str], document["metadata"].get("labels") or {})

    def create_namespace(self, namespace: str, labels: Mapping[str, str]) -> None:
        document = {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {"name": namespace, "labels": dict(labels)},
        }
        completed = subprocess.run(
            ["kubectl", "create", "--filename", "-"],  # noqa: S607 - trusted executable, no shell
            input=json.dumps(document),
            capture_output=True,
            text=True,
            check=False,
            shell=False,
        )
        if completed.returncode:
            raise InfrastructureError(completed.stderr.strip())

    def delete_namespace(self, namespace: str) -> None:
        self._run(["kubectl", "delete", "namespace", namespace, "--wait=true"])

    def evidence(self, namespace: str) -> Mapping[str, str]:
        evidence: dict[str, str] = {}
        output = self._run(
            ["kubectl", "get", "pods,events", "--namespace", namespace, "--output", "yaml"]
        )
        evidence["kubernetes-resources.yaml"] = output or ""
        pods_output = self._run(
            ["kubectl", "get", "pods", "--namespace", namespace, "--output", "json"]
        )
        pods = json.loads(pods_output or "{}").get("items", [])
        for pod in pods:
            name = pod["metadata"]["name"]
            logs = self._run(
                [
                    "kubectl",
                    "logs",
                    name,
                    "--namespace",
                    namespace,
                    "--all-containers=true",
                    "--prefix=true",
                ]
            )
            evidence[f"kubernetes-{name}.log"] = logs or ""
        return evidence


class KubernetesLifecycle:
    """Own one uniquely labelled namespace and never adopt an existing namespace."""

    def __init__(
        self,
        backend: KubernetesBackend,
        evidence_dir: Path,
        configuration_id: str,
        *,
        run_id: str | None = None,
        redactor: Redactor | None = None,
        infrastructure_attempts: int = 2,
    ) -> None:
        self._backend = backend
        self._evidence_dir = evidence_dir
        self._run_id = _safe_name(run_id or uuid.uuid4().hex[:16])
        suffix = configuration_id.removeprefix("cfg-")[:10]
        self.namespace = f"d0-a-{self._run_id}-{suffix}"[:63].rstrip("-")
        self._redactor = redactor or Redactor.from_environment()
        self._attempts = infrastructure_attempts
        self._started = False

    @property
    def _labels(self) -> dict[str, str]:
        return {_OWNED: "true", _RUN: self._run_id, _PROJECT: self.namespace}

    def start(self) -> None:
        if self._backend.namespace_labels(self.namespace) is not None:
            raise OwnershipError(f"refusing to adopt existing namespace {self.namespace}")
        try:
            retry_infrastructure(
                lambda: self._backend.create_namespace(self.namespace, self._labels),
                self._attempts,
            )
            self._started = True
            self._require_owned()
        except (InfrastructureError, OwnershipError):
            if not self._started and self._backend.namespace_labels(self.namespace) is not None:
                self._require_owned()
                self._started = True
            if self._started:
                self._require_owned()
                self.preserve_evidence()
                with contextlib.suppress(InfrastructureError, OwnershipError):
                    self.cleanup()
            raise

    def preserve_evidence(self) -> None:
        if not self._started:
            return
        try:
            evidence = self._backend.evidence(self.namespace)
        except InfrastructureError as error:
            evidence = {"kubernetes-evidence-error.log": str(error)}
        for name, value in evidence.items():
            if Path(name).name != name or not name:
                raise OwnershipError(f"unsafe Kubernetes evidence name: {name}")
            self._redactor.write_text(self._evidence_dir / name, value)

    def cleanup(self) -> None:
        if not self._started or self._backend.namespace_labels(self.namespace) is None:
            return
        self._require_owned()
        self._backend.delete_namespace(self.namespace)
        self._started = False

    def _require_owned(self) -> None:
        labels = self._backend.namespace_labels(self.namespace)
        if labels is None:
            raise OwnershipError(f"owned namespace disappeared: {self.namespace}")
        if any(labels.get(key) != value for key, value in self._labels.items()):
            raise OwnershipError(f"refusing user-owned or foreign namespace {self.namespace}")


def _file_arguments(files: Sequence[Path]) -> list[str]:
    return [argument for path in files for argument in ("--file", str(path))]


def _safe_name(value: str) -> str:
    normalized = re.sub("[^a-z0-9-]", "-", value.lower()).strip("-")
    if not normalized:
        raise ValueError("run identifier must contain an alphanumeric character")
    return normalized[:24].rstrip("-")
