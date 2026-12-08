# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic Docker Compose and module-conditional Helm renderers."""

from __future__ import annotations

import hashlib
import ipaddress
import json
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from d0.deployment.catalog import (
    CatalogView,
    DeploymentCatalog,
    Exposure,
    InitializationJob,
    OperationalJob,
    Probe,
    ResourceRequirements,
    Service,
    ServiceKind,
    Volume,
    canonical_quantity,
    probe_command,
)
from d0.deployment.overlay import EnvironmentOverlay, validate_overlay

JsonObject = dict[str, Any]


def _view(catalog: DeploymentCatalog, overlay: EnvironmentOverlay) -> CatalogView:
    errors = validate_overlay(overlay, catalog)
    if errors:
        raise ValueError("; ".join(errors))
    return catalog.select(overlay.modules)


def _labels(kind: str, name: str, module: str) -> dict[str, str]:
    return {
        "app.kubernetes.io/name": name,
        "app.kubernetes.io/managed-by": "d0",
        "d0.dev/module": module,
        "d0.dev/kind": kind,
        f"d0.dev/{kind}": name,
    }


def _string(value: str | int | float | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def compose_value(value: str) -> str:
    """Preserve a literal dollar sign through Compose environment interpolation."""

    return value.replace("$", "$$")


def _environment(config_refs: tuple[str, ...], overlay: EnvironmentOverlay) -> dict[str, str]:
    return {name: _string(overlay.config[name]) for name in config_refs}


def _service_discovery_environment(
    view: CatalogView, overlay: EnvironmentOverlay, *, namespaced: bool
) -> dict[str, str]:
    return {
        f"D0_SERVICE_{name.upper().replace('-', '_')}_HOST": (
            f"{overlay.release}-{name}" if namespaced else name
        )
        for name, service in view.services.items()
        if service.port is not None
    }


def _retention_environment(overlay: EnvironmentOverlay) -> dict[str, str]:
    if overlay.retention is None:
        return {}
    return {
        "D0_RETENTION_GENERATIONS": str(overlay.retention.generations),
        "D0_RETENTION_DAYS": str(overlay.retention.days),
        "D0_RETENTION_PRUNE": _string(overlay.retention.prune),
        "D0_RETENTION_CHECKS": _string(overlay.retention.checks),
    }


def _probe_environment(service: Service) -> dict[str, str]:
    """Expose the complete health contract to the Compose workload supervisor.

    Docker only has one native health check. The native check is readiness; the explicit
    startup/liveness variables are part of the d0 Compose image contract and are audited,
    rather than silently discarded or presented as Docker-native probes.
    """

    environment: dict[str, str] = {}
    for role, probe in (
        ("STARTUP", service.health.startup),
        ("READINESS", service.health.readiness),
        ("LIVENESS", service.health.liveness),
    ):
        prefix = f"D0_{role}_PROBE"
        environment[f"{prefix}_COMMAND"] = json.dumps(
            probe_command(probe.test), separators=(",", ":")
        )
        environment[f"{prefix}_INTERVAL_SECONDS"] = str(probe.interval_seconds)
        environment[f"{prefix}_TIMEOUT_SECONDS"] = str(probe.timeout_seconds)
        environment[f"{prefix}_RETRIES"] = str(probe.retries)
        environment[f"{prefix}_START_PERIOD_SECONDS"] = str(probe.start_period_seconds)
    return environment


def _secret_path(alias: str, key: str) -> str:
    return f"/run/secrets/{alias}/{key}"


def _compose_secret_mounts(
    aliases: tuple[str, ...],
    overlay: EnvironmentOverlay,
    entry: Service | InitializationJob | OperationalJob,
) -> list[JsonObject]:
    return [
        {
            "source": alias,
            "target": _secret_path(alias, overlay.secrets[alias].key),
            "uid": str(entry.user_id),
            "gid": str(entry.group_id),
            "mode": 0o440,
        }
        for alias in aliases
    ]


def _compose_secret_definitions(
    aliases: tuple[str, ...] | frozenset[str] | set[str], overlay: EnvironmentOverlay
) -> dict[str, JsonObject]:
    definitions: dict[str, JsonObject] = {}
    for alias in sorted(aliases):
        reference = overlay.secrets[alias]
        if reference.file is not None:
            definitions[alias] = {"name": reference.name, "file": reference.file}
        else:
            definitions[alias] = {"name": reference.name, "external": True}
    return definitions


def _compose_secret_environment(
    aliases: tuple[str, ...], overlay: EnvironmentOverlay
) -> dict[str, str]:
    return {
        f"D0_SECRET_{alias.upper().replace('-', '_')}_FILE": _secret_path(
            alias, overlay.secrets[alias].key
        )
        for alias in aliases
    }


_TLS_CERTIFICATE_ALIAS = "_d0_tls_certificate"
_TLS_PRIVATE_KEY_ALIAS = "_d0_tls_private_key"


def _tls_secret_definitions(overlay: EnvironmentOverlay) -> dict[str, JsonObject]:
    if not overlay.tls.enabled:
        return {}
    certificate = overlay.tls.certificate_secret
    if certificate is None:
        raise ValueError("enabled TLS requires a certificate secret")
    if overlay.tls.certificate_file is not None and overlay.tls.private_key_file is not None:
        return {
            _TLS_CERTIFICATE_ALIAS: {
                "name": certificate,
                "file": overlay.tls.certificate_file,
            },
            _TLS_PRIVATE_KEY_ALIAS: {
                "name": f"{certificate}-tls-key",
                "file": overlay.tls.private_key_file,
            },
        }
    return {
        _TLS_CERTIFICATE_ALIAS: {"name": certificate, "external": True},
        _TLS_PRIVATE_KEY_ALIAS: {"name": f"{certificate}-tls-key", "external": True},
    }


def _compose_tls_mounts(overlay: EnvironmentOverlay, entry: Service) -> list[JsonObject]:
    if not overlay.tls.enabled:
        return []
    ownership = {"uid": str(entry.user_id), "gid": str(entry.group_id), "mode": 0o400}
    return [
        {
            "source": _TLS_CERTIFICATE_ALIAS,
            "target": "/run/d0-tls/tls.crt",
            **ownership,
        },
        {
            "source": _TLS_PRIVATE_KEY_ALIAS,
            "target": "/run/d0-tls/tls.key",
            **ownership,
        },
    ]


def _proxy_policy_environment(
    name: str, service: Service, overlay: EnvironmentOverlay
) -> dict[str, str]:
    """Render the workload-owned proxy and administrative source policy once."""

    if service.exposure is Exposure.INTERNAL:
        return {}
    environment = {
        "D0_TRUSTED_PROXIES": json.dumps(list(overlay.trusted_proxies), separators=(",", ":")),
        "D0_TRUSTED_PROXY_COUNT": str(overlay.trusted_proxy_count),
    }
    exposure = overlay.exposures.get(name)
    if service.exposure is Exposure.MANAGEMENT and exposure is not None and exposure.enabled:
        allowlist = exposure.allowlist or (str(ipaddress.ip_network(exposure.host, strict=False)),)
        environment["D0_EXPOSURE_ALLOWLIST"] = json.dumps(list(allowlist), separators=(",", ":"))
    return environment


def service_uses_tls(name: str, service: Service, overlay: EnvironmentOverlay) -> bool:
    exposure = overlay.exposures.get(name)
    return bool(
        service.exposure is Exposure.PUBLIC
        and exposure is not None
        and exposure.enabled
        and overlay.tls.enabled
    )


def _origin_host_map(overlay: EnvironmentOverlay) -> str:
    """Map exact Host headers to fixed canonical origins; never derive redirect targets."""

    return "\n".join(
        f'"{urlsplit(origin).netloc}" "{origin}";' for origin in overlay.public_origins
    )


def exposure_environment(
    name: str, service: Service, overlay: EnvironmentOverlay
) -> dict[str, str]:
    exposure = overlay.exposures.get(name)
    if exposure is None or not exposure.enabled or service.exposure is not Exposure.PUBLIC:
        return {}
    allowlist = exposure.allowlist or ("0.0.0.0/0", "::/0")
    environment = {
        "D0_PUBLIC_ORIGINS": json.dumps(list(overlay.public_origins), separators=(",", ":")),
        "D0_EXPOSURE_ALLOWLIST": json.dumps(list(allowlist), separators=(",", ":")),
        "D0_EXPOSURE_ALLOW_RULES": " ".join(f"allow {cidr};" for cidr in allowlist),
        "D0_TLS_ENABLED": _string(overlay.tls.enabled),
        "D0_TLS_VERIFY": _string(overlay.tls.verify),
        "D0_HSTS": "max-age=31536000" if overlay.tls.enabled and overlay.tls.verify else "",
        "D0_TLS_LISTEN": "ssl" if overlay.tls.enabled else "",
        "D0_TLS_CERTIFICATE_DIRECTIVES": (
            "ssl_certificate /run/d0-tls/tls.crt; ssl_certificate_key /run/d0-tls/tls.key;"
            if overlay.tls.enabled
            else ""
        ),
        "D0_ORIGIN_HOST_MAP": _origin_host_map(overlay),
        "D0_HEALTH_HOST": (
            urlsplit(overlay.public_origins[0]).netloc if overlay.public_origins else ""
        ),
        "D0_REAL_IP_DIRECTIVES": (
            "\n".join(
                (
                    *(f"set_real_ip_from {cidr};" for cidr in overlay.trusted_proxies),
                    "real_ip_header X-Forwarded-For;",
                    "real_ip_recursive on;",
                )
            )
            if overlay.trusted_proxies
            else ""
        ),
    }
    if overlay.tls.enabled:
        environment.update(
            {
                "D0_TLS_CERTIFICATE_FILE": "/run/d0-tls/tls.crt",
                "D0_TLS_PRIVATE_KEY_FILE": "/run/d0-tls/tls.key",
            }
        )
    return environment


def _digest(
    entry: Service | InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
    *,
    secrets: bool,
) -> str:
    if secrets:
        data: object = {
            "revision": overlay.rollout_revision,
            "references": {
                alias: {
                    "name": overlay.secrets[alias].name,
                    "key": overlay.secrets[alias].key,
                }
                for alias in entry.secret_refs
            },
        }
    else:
        data = {
            "revision": overlay.rollout_revision,
            "config": {name: overlay.config[name] for name in entry.config_refs},
        }
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _rollout_metadata(
    entry: Service | InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
) -> dict[str, str]:
    return {
        "d0.dev/config-digest": _digest(entry, overlay, secrets=False),
        "d0.dev/secret-digest": _digest(entry, overlay, secrets=True),
    }


def compose_arguments(arguments: tuple[str, ...]) -> list[str]:
    """Preserve literal dollar signs through Compose's environment interpolation."""

    return [compose_value(argument) for argument in arguments]


def _compose_environment(environment: dict[str, str]) -> dict[str, str]:
    return {name: compose_value(value) for name, value in environment.items()}


def _compose_health(service: Service) -> JsonObject:
    probe = service.health.readiness
    return {
        "test": compose_arguments(probe.test),
        "interval": f"{probe.interval_seconds}s",
        "timeout": f"{probe.timeout_seconds}s",
        "retries": probe.retries,
        "start_period": f"{service.health.startup.start_period_seconds}s",
    }


def _compose_depends(
    entry: Service | InitializationJob | OperationalJob, view: CatalogView
) -> dict[str, JsonObject]:
    dependencies: dict[str, JsonObject] = {
        name: {"condition": "service_healthy"} for name in entry.dependencies.services
    }
    dependencies.update(
        {name: {"condition": "service_completed_successfully"} for name in entry.dependencies.jobs}
    )
    return dependencies


def _resources(resources: ResourceRequirements | None) -> JsonObject | None:
    if resources is None:
        return None
    return {
        "requests": {"cpu": resources.requests.cpu, "memory": resources.requests.memory},
        "limits": {"cpu": resources.limits.cpu, "memory": resources.limits.memory},
    }


def _compose_resources(resources: ResourceRequirements | None) -> JsonObject | None:
    if resources is None:
        return None
    return {
        "reservations": {
            "cpus": canonical_quantity(resources.requests.cpu),
            "memory": canonical_quantity(resources.requests.memory, memory=True),
        },
        "limits": {
            "cpus": canonical_quantity(resources.limits.cpu),
            "memory": canonical_quantity(resources.limits.memory, memory=True),
        },
    }


def _security_context(
    entry: Service | InitializationJob | OperationalJob | None = None,
) -> JsonObject:
    return {
        "runAsNonRoot": True,
        "runAsUser": entry.user_id if entry is not None else 1000,
        "runAsGroup": entry.group_id if entry is not None else 1000,
        "allowPrivilegeEscalation": False,
        "readOnlyRootFilesystem": entry.read_only_root if entry is not None else True,
        "capabilities": {"drop": ["ALL"]},
        "seccompProfile": {"type": "RuntimeDefault"},
    }


def render_compose(catalog: DeploymentCatalog, overlay: EnvironmentOverlay) -> str:
    """Render a complete Compose file with no interpolation of secret values."""

    view = _view(catalog, overlay)
    services: dict[str, JsonObject] = {}
    for name, service in view.services.items():
        rendered: JsonObject = {
            "image": overlay.images[name],
            "restart": "unless-stopped",
            "labels": {
                **_labels("service", name, service.module),
                "d0.dev/exposure": service.exposure.value,
                "d0.dev/run": overlay.namespace,
                **_rollout_metadata(service, overlay),
            },
            "environment": _compose_environment(
                {
                    **_environment(service.config_refs, overlay),
                    **_proxy_policy_environment(name, service, overlay),
                    **_service_discovery_environment(view, overlay, namespaced=False),
                    **_compose_secret_environment(service.secret_refs, overlay),
                    **_probe_environment(service),
                    **exposure_environment(name, service, overlay),
                }
            ),
            "secrets": [
                *_compose_secret_mounts(service.secret_refs, overlay, service),
                *(
                    _compose_tls_mounts(overlay, service)
                    if service_uses_tls(name, service, overlay)
                    else []
                ),
            ],
            "networks": list(service.networks),
            "healthcheck": _compose_health(service),
            "read_only": service.read_only_root,
            "privileged": False,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "user": f"{service.user_id}:{service.group_id}",
            "tmpfs": ["/tmp:rw,noexec,nosuid,size=64m"],  # noqa: S108 - bounded container tmpfs
            "stop_grace_period": f"{service.stop_grace_seconds}s",
            "deploy": {"replicas": overlay.replicas.get(name, 1)},
        }
        if service.command is not None:
            rendered["command"] = compose_arguments(service.command)
        resources = _compose_resources(overlay.resources.get(name))
        if resources is not None:
            rendered["deploy"]["resources"] = resources
        if service.volume_mounts:
            rendered["volumes"] = [
                {
                    "type": "volume",
                    **({"source": mount.name} if mount.name in view.retained_volumes else {}),
                    "target": mount.path,
                    "read_only": mount.read_only,
                }
                for mount in service.volume_mounts
            ]
        dependencies = _compose_depends(service, view)
        if dependencies:
            rendered["depends_on"] = dependencies
        exposure = overlay.exposures.get(name)
        if exposure is not None and exposure.enabled:
            rendered["ports"] = [
                {
                    "host_ip": exposure.host,
                    "published": exposure.port,
                    "target": service.port,
                    "protocol": "tcp",
                }
            ]
        services[name] = rendered

    for name, initialization_job in view.jobs.items():
        services[name] = _compose_job(name, initialization_job, overlay, view, operational=False)
    for name, operational_job in view.operational_jobs.items():
        services[name] = _compose_job(name, operational_job, overlay, view, operational=True)

    network_entries: tuple[Service | InitializationJob, ...] = (
        *view.services.values(),
        *view.jobs.values(),
    )
    document: JsonObject = {
        "name": overlay.namespace,
        "services": services,
        "volumes": {
            name: {
                "name": f"{overlay.namespace}_{name}",
                "labels": {
                    **_labels("volume", name, volume.module),
                    "d0.dev/owner": volume.owner,
                    "d0.dev/run": overlay.namespace,
                },
            }
            for name, volume in view.retained_volumes.items()
        },
        "networks": {
            name: {
                "name": f"{overlay.namespace}_{name}",
                "internal": network.internal,
                "labels": {
                    **_labels("network", name, network.module),
                    "d0.dev/run": overlay.namespace,
                },
            }
            for name, network in view.networks.items()
            if any(name in entry.networks for entry in network_entries)
            or any(name in job.networks for job in view.operational_jobs.values())
        },
        "secrets": {
            **_compose_secret_definitions(view.secret_refs, overlay),
            **_tls_secret_definitions(overlay),
        },
    }
    return yaml.safe_dump(document, sort_keys=False, explicit_start=True)


def _compose_job(
    name: str,
    job: InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
    *,
    operational: bool,
) -> JsonObject:
    rendered: JsonObject = {
        "image": overlay.images[name],
        "restart": "no",
        "labels": {
            **_labels("operational-job" if operational else "job", name, job.module),
            "d0.dev/run": overlay.namespace,
            **_rollout_metadata(job, overlay),
        },
        "environment": _compose_environment(
            {
                **_environment(job.config_refs, overlay),
                **_service_discovery_environment(view, overlay, namespaced=False),
                **_compose_secret_environment(job.secret_refs, overlay),
            }
        ),
        "secrets": _compose_secret_mounts(job.secret_refs, overlay, job),
        "networks": list(job.networks),
        "read_only": job.read_only_root,
        "privileged": False,
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "user": f"{job.user_id}:{job.group_id}",
        "tmpfs": ["/tmp:rw,noexec,nosuid,size=64m"],  # noqa: S108 - bounded container tmpfs
    }
    if job.command is not None:
        rendered["command"] = compose_arguments(job.command)
    if job.volume_mounts:
        rendered["volumes"] = [
            {
                "type": "volume",
                **({"source": mount.name} if mount.name in view.retained_volumes else {}),
                "target": mount.path,
                "read_only": mount.read_only,
            }
            for mount in job.volume_mounts
        ]
    resources = _compose_resources(overlay.resources.get(name))
    if resources is not None:
        rendered["deploy"] = {"resources": resources}
    if operational:
        rendered["profiles"] = ["operations"]
        if isinstance(job, OperationalJob) and job.retention and overlay.retention is not None:
            rendered["environment"].update(_retention_environment(overlay))
            rendered["labels"]["d0.dev/retention-generations"] = str(overlay.retention.generations)
            rendered["labels"]["d0.dev/retention-days"] = str(overlay.retention.days)
        schedule = overlay.schedules.get(name)
        if schedule is not None:
            rendered["labels"]["d0.dev/schedule"] = schedule.cron
            rendered["labels"]["d0.dev/timeout-seconds"] = str(schedule.timeout_seconds)
    dependencies = _compose_depends(job, view)
    if dependencies:
        rendered["depends_on"] = dependencies
    if isinstance(job, InitializationJob):
        rendered["restart"] = f"on-failure:{job.max_attempts - 1}"
        rendered["labels"]["d0.dev/max-attempts"] = str(job.max_attempts)
        rendered["environment"].update(
            {
                "D0_INIT_MAX_ATTEMPTS": str(job.max_attempts),
                "D0_INIT_BACKOFF_SECONDS": str(job.backoff_seconds),
                "D0_INIT_TIMEOUT_SECONDS": str(job.timeout_seconds),
            }
        )
    return rendered


@dataclass(frozen=True)
class HelmChart:
    """A real, static-template Helm chart; values never contain secret material."""

    files: dict[str, str]

    @property
    def manifest_yaml(self) -> str:
        return self.files["templates/resources.yaml"]

    def documents(self) -> list[JsonObject]:
        return [
            document
            for document in yaml.safe_load_all(self.manifest_yaml)
            if isinstance(document, dict)
        ]

    def write(self, directory: Path) -> None:
        for relative, content in self.files.items():
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")


def render_helm(catalog: DeploymentCatalog, overlay: EnvironmentOverlay) -> HelmChart:
    """Render one chart containing only the selected modules' resources."""

    view = _view(catalog, overlay)
    documents: list[JsonObject] = []
    documents.extend(_rbac(overlay))
    documents.extend(_pvc(name, volume, overlay) for name, volume in view.retained_volumes.items())
    documents.extend(
        _kube_service(name, service, overlay)
        for name, service in view.services.items()
        if service.port is not None
    )
    documents.extend(
        _workload(name, service, overlay, view) for name, service in view.services.items()
    )
    documents.extend(_init_job(name, job, overlay, view) for name, job in view.jobs.items())
    documents.extend(
        _cron_job(name, job, overlay, view) for name, job in view.operational_jobs.items()
    )
    documents.extend(
        _network_policy(name, service, overlay, view) for name, service in view.services.items()
    )
    documents.extend(
        _job_network_policy(name, job, overlay, view, operational=False)
        for name, job in view.jobs.items()
    )
    documents.extend(
        _job_network_policy(name, job, overlay, view, operational=True)
        for name, job in view.operational_jobs.items()
    )
    documents.extend(
        ingress
        for name, service in view.services.items()
        if (ingress := _ingress(name, service, overlay)) is not None
    )
    manifest = yaml.safe_dump_all(documents, sort_keys=False, explicit_start=True)
    values = {
        "namespace": overlay.namespace,
        "release": overlay.release,
        "modules": sorted(overlay.modules),
        "rolloutRevision": overlay.rollout_revision,
        "secretReferences": {
            alias: {"name": overlay.secrets[alias].name, "key": overlay.secrets[alias].key}
            for alias in sorted(view.secret_refs)
        },
    }
    chart = {
        "apiVersion": "v2",
        "name": overlay.release,
        "description": "d0 module-conditional deployment",
        "type": "application",
        "version": "0.1.0",
    }
    return HelmChart(
        {
            "Chart.yaml": yaml.safe_dump(chart, sort_keys=False),
            "values.yaml": yaml.safe_dump(values, sort_keys=False),
            "templates/resources.yaml": manifest,
            ".helmignore": "*.swp\n.git/\n",
        }
    )


def _metadata(kind: str, name: str, module: str, overlay: EnvironmentOverlay) -> JsonObject:
    return {
        "name": f"{overlay.release}-{name}",
        "namespace": overlay.namespace,
        "labels": _labels(kind, name, module),
    }


def _rbac(overlay: EnvironmentOverlay) -> list[JsonObject]:
    labels = {"app.kubernetes.io/managed-by": "d0", "d0.dev/kind": "initialization"}
    return [
        {
            "apiVersion": "v1",
            "kind": "ServiceAccount",
            "metadata": {
                "name": f"{overlay.release}-dependency-waiter",
                "namespace": overlay.namespace,
                "labels": labels,
            },
        },
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "Role",
            "metadata": {
                "name": f"{overlay.release}-dependency-waiter",
                "namespace": overlay.namespace,
                "labels": labels,
            },
            "rules": [
                {
                    "apiGroups": ["batch"],
                    "resources": ["jobs"],
                    "verbs": ["get", "list", "watch"],
                },
                {
                    "apiGroups": [""],
                    "resources": ["pods"],
                    "verbs": ["get", "list", "watch"],
                },
            ],
        },
        {
            "apiVersion": "rbac.authorization.k8s.io/v1",
            "kind": "RoleBinding",
            "metadata": {
                "name": f"{overlay.release}-dependency-waiter",
                "namespace": overlay.namespace,
                "labels": labels,
            },
            "roleRef": {
                "apiGroup": "rbac.authorization.k8s.io",
                "kind": "Role",
                "name": f"{overlay.release}-dependency-waiter",
            },
            "subjects": [
                {
                    "kind": "ServiceAccount",
                    "name": f"{overlay.release}-dependency-waiter",
                    "namespace": overlay.namespace,
                }
            ],
        },
    ]


def _pvc(name: str, volume: Volume, overlay: EnvironmentOverlay) -> JsonObject:
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {
            "name": f"{overlay.release}-{name}",
            "namespace": overlay.namespace,
            "labels": {
                **_labels("volume", name, volume.module),
                "d0.dev/owner": volume.owner,
            },
            "annotations": {"helm.sh/resource-policy": "keep"},
        },
        "spec": {
            "accessModes": [volume.access_mode],
            "resources": {"requests": {"storage": overlay.volume_sizes.get(name, "1Gi")}},
        },
    }


def _kube_service(name: str, service: Service, overlay: EnvironmentOverlay) -> JsonObject:
    spec: JsonObject = {
        "type": "ClusterIP",
        "selector": {"d0.dev/service": name},
        "ports": [{"name": "application", "port": service.port or 1, "targetPort": "application"}],
    }
    if service.kind is ServiceKind.STATEFUL:
        spec["clusterIP"] = "None"
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": _metadata("service", name, service.module, overlay),
        "spec": spec,
    }


def _workload(
    name: str,
    service: Service,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> JsonObject:
    kind = "StatefulSet" if service.kind is ServiceKind.STATEFUL else "Deployment"
    api_version = "apps/v1"
    pod = _pod_spec(name, service, overlay, view, kind="service")
    spec: JsonObject = {
        "replicas": overlay.replicas.get(name, 1),
        "selector": {"matchLabels": {"d0.dev/service": name}},
        "serviceName": f"{overlay.release}-{name}",
        "template": pod,
    }
    if kind == "Deployment":
        spec.pop("serviceName")
        spec["strategy"] = {"type": service.effective_rollout.value}
        spec["progressDeadlineSeconds"] = 600
    else:
        spec["podManagementPolicy"] = "OrderedReady"
        spec["updateStrategy"] = {"type": "RollingUpdate"}
    return {
        "apiVersion": api_version,
        "kind": kind,
        "metadata": _metadata("service", name, service.module, overlay),
        "spec": spec,
    }


def _pod_spec(
    name: str,
    entry: Service | InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
    *,
    kind: str,
) -> JsonObject:
    labels = _labels(kind, name, entry.module)
    if isinstance(entry, Service):
        labels["d0.dev/exposure"] = entry.exposure.value
    annotations = {
        **_rollout_metadata(entry, overlay),
        "d0.dev/depends-on-services": ",".join(entry.dependencies.services),
        "d0.dev/depends-on-jobs": ",".join(entry.dependencies.jobs),
        "d0.dev/secret-references": ",".join(entry.secret_refs),
        "d0.dev/networks": ",".join(entry.networks),
    }
    proxy_environment = (
        _proxy_policy_environment(name, entry, overlay) if isinstance(entry, Service) else {}
    )
    container: JsonObject = {
        "name": "main",
        "image": overlay.images[name],
        "imagePullPolicy": "IfNotPresent",
        "env": [
            *(
                {"name": key, "value": value}
                for key, value in _environment(entry.config_refs, overlay).items()
            ),
            *({"name": key, "value": value} for key, value in proxy_environment.items()),
            *(
                {"name": key, "value": value}
                for key, value in _service_discovery_environment(
                    view, overlay, namespaced=True
                ).items()
            ),
            *(
                {"name": key, "value": value}
                for key, value in (
                    exposure_environment(name, entry, overlay) if isinstance(entry, Service) else {}
                ).items()
            ),
            *(
                {
                    "name": f"D0_SECRET_{alias.upper().replace('-', '_')}",
                    "valueFrom": {
                        "secretKeyRef": {
                            "name": overlay.secrets[alias].name,
                            "key": overlay.secrets[alias].key,
                        }
                    },
                }
                for alias in entry.secret_refs
            ),
            *(
                {
                    "name": f"D0_SECRET_{alias.upper().replace('-', '_')}_FILE",
                    "value": _secret_path(alias, overlay.secrets[alias].key),
                }
                for alias in entry.secret_refs
            ),
        ],
        "securityContext": _security_context(entry),
        "volumeMounts": [
            {"name": "tmp", "mountPath": "/tmp"},  # noqa: S108 - bounded container emptyDir
            *(
                {
                    "name": f"secret-{alias}",
                    "mountPath": f"/run/secrets/{alias}",
                    "readOnly": True,
                }
                for alias in entry.secret_refs
            ),
        ],
    }
    if isinstance(entry, Service) and service_uses_tls(name, entry, overlay):
        container["volumeMounts"].extend(
            [
                {
                    "name": "d0-tls-certificate",
                    "mountPath": "/run/d0-tls/tls.crt",
                    "subPath": "tls.crt",
                    "readOnly": True,
                },
                {
                    "name": "d0-tls-private-key",
                    "mountPath": "/run/d0-tls/tls.key",
                    "subPath": "tls.key",
                    "readOnly": True,
                },
            ]
        )
    if entry.command is not None:
        container["command"] = list(entry.command)
    if isinstance(entry, InitializationJob):
        container["env"].extend(
            {
                "name": key,
                "value": value,
            }
            for key, value in {
                "D0_INIT_MAX_ATTEMPTS": str(entry.max_attempts),
                "D0_INIT_BACKOFF_SECONDS": str(entry.backoff_seconds),
                "D0_INIT_TIMEOUT_SECONDS": str(entry.timeout_seconds),
            }.items()
        )
    if isinstance(entry, OperationalJob) and entry.retention:
        container["env"].extend(
            {"name": key, "value": value} for key, value in _retention_environment(overlay).items()
        )
    resources = _resources(overlay.resources.get(name))
    if resources is not None:
        container["resources"] = resources
    if isinstance(entry, Service):
        if entry.port is not None:
            container["ports"] = [{"name": "application", "containerPort": entry.port}]
        container["startupProbe"] = _kube_probe(entry.health.startup)
        container["readinessProbe"] = _kube_probe(entry.health.readiness)
        container["livenessProbe"] = _kube_probe(entry.health.liveness)
        for mount in entry.volume_mounts:
            container["volumeMounts"].append(
                {"name": mount.name, "mountPath": mount.path, "readOnly": mount.read_only}
            )
    else:
        for mount in entry.volume_mounts:
            container["volumeMounts"].append(
                {"name": mount.name, "mountPath": mount.path, "readOnly": mount.read_only}
            )
    init_containers = _wait_containers(entry, overlay, view)
    wait_resources = _resources(overlay.resources.get(name))
    for init_container in init_containers:
        init_container["volumeMounts"] = [
            {"name": "tmp", "mountPath": "/tmp"}  # noqa: S108 - bounded container emptyDir
        ]
        if wait_resources is not None:
            init_container["resources"] = wait_resources
    spec: JsonObject = {
        "automountServiceAccountToken": bool(init_containers),
        "serviceAccountName": f"{overlay.release}-dependency-waiter",
        "securityContext": {"runAsNonRoot": True, "fsGroup": entry.group_id},
        "terminationGracePeriodSeconds": entry.stop_grace_seconds
        if isinstance(entry, Service)
        else 30,
        "initContainers": init_containers,
        "containers": [container],
        "volumes": [{"name": "tmp", "emptyDir": {"sizeLimit": "64Mi"}}],
        "restartPolicy": "Never" if kind != "service" else "Always",
    }
    spec["volumes"].extend(
        {
            "name": mount.name,
            "persistentVolumeClaim": {"claimName": f"{overlay.release}-{mount.name}"},
        }
        if mount.name in view.retained_volumes
        else {"name": mount.name, "emptyDir": {}}
        for mount in entry.volume_mounts
    )
    spec["volumes"].extend(
        {
            "name": f"secret-{alias}",
            "secret": {
                "secretName": overlay.secrets[alias].name,
                "items": [{"key": overlay.secrets[alias].key, "path": overlay.secrets[alias].key}],
                "defaultMode": 0o440,
            },
        }
        for alias in entry.secret_refs
    )
    if isinstance(entry, Service) and service_uses_tls(name, entry, overlay):
        certificate = overlay.tls.certificate_secret
        if certificate is None:
            raise ValueError("enabled TLS requires a certificate secret")
        spec["volumes"].extend(
            [
                {
                    "name": "d0-tls-certificate",
                    "secret": {
                        "secretName": certificate,
                        "items": [{"key": "tls.crt", "path": "tls.crt"}],
                        "defaultMode": 0o440,
                    },
                },
                {
                    "name": "d0-tls-private-key",
                    "secret": {
                        "secretName": certificate,
                        "items": [{"key": "tls.key", "path": "tls.key"}],
                        "defaultMode": 0o440,
                    },
                },
            ]
        )
    pod = {"metadata": {"labels": labels, "annotations": annotations}, "spec": spec}
    annotations["d0.dev/pod-config-digest"] = _pod_configuration_digest(pod)
    return pod


def _pod_configuration_digest(pod: JsonObject) -> str:
    """Hash the complete nonsecret Pod contract, including external reference identity."""

    encoded = json.dumps(pod, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _wait_containers(
    entry: Service | InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> list[JsonObject]:
    containers: list[JsonObject] = []
    wait_environment: list[JsonObject] = []
    if overlay.control_plane_cidrs:
        control_plane = ipaddress.ip_network(overlay.control_plane_cidrs[0]).network_address
        wait_environment = [
            {"name": "KUBERNETES_SERVICE_HOST", "value": str(control_plane)},
            {"name": "KUBERNETES_SERVICE_PORT", "value": str(overlay.control_plane_port)},
        ]
    for dependency in entry.dependencies.services:
        containers.append(
            {
                "name": f"wait-service-{dependency}",
                "image": overlay.utility_image,
                "imagePullPolicy": "IfNotPresent",
                "command": [
                    "kubectl",
                    "wait",
                    "--namespace",
                    overlay.namespace,
                    "--for=condition=ready",
                    "pod",
                    "-l",
                    f"d0.dev/service={dependency}",
                    f"--timeout={max(60, _start_period(entry))}s",
                ],
                "env": wait_environment,
                "securityContext": _security_context(),
            }
        )
    for dependency in entry.dependencies.jobs:
        job_name = initialization_instance_name(dependency, view.jobs[dependency], overlay, view)
        containers.append(
            {
                "name": f"wait-job-{dependency}",
                "image": overlay.utility_image,
                "imagePullPolicy": "IfNotPresent",
                "command": [
                    "kubectl",
                    "wait",
                    "--namespace",
                    overlay.namespace,
                    "--for=condition=complete",
                    f"job/{job_name}",
                    f"--timeout={max(60, _start_period(entry))}s",
                ],
                "env": wait_environment,
                "securityContext": _security_context(),
            }
        )
    return containers


def _start_period(entry: Service | InitializationJob | OperationalJob) -> int:
    if isinstance(entry, Service):
        return entry.health.startup.start_period_seconds + 300
    if isinstance(entry, InitializationJob):
        return entry.max_attempts * entry.backoff_seconds * 60
    return 600


def _kube_probe(probe: Probe) -> JsonObject:
    command = probe_command(probe.test)
    return {
        "exec": {"command": command},
        "periodSeconds": probe.interval_seconds,
        "timeoutSeconds": probe.timeout_seconds,
        "failureThreshold": probe.retries,
        "initialDelaySeconds": probe.start_period_seconds,
    }


def initialization_instance_name(
    name: str,
    job: InitializationJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> str:
    """Hash every immutable Job/Pod field so upgrades create a replacement Job."""

    immutable = {
        "backoffLimit": job.max_attempts - 1,
        "activeDeadlineSeconds": job.timeout_seconds,
        "template": _pod_spec(name, job, overlay, view, kind="job"),
    }
    encoded = json.dumps(immutable, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(encoded).hexdigest()[:12]
    return f"{overlay.release}-{name}-{digest}"


def _init_job(
    name: str,
    job: InitializationJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> JsonObject:
    pod = _pod_spec(name, job, overlay, view, kind="job")
    pod["spec"]["restartPolicy"] = "Never"
    metadata = _metadata("job", name, job.module, overlay)
    metadata["name"] = initialization_instance_name(name, job, overlay, view)
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": metadata,
        "spec": {
            "backoffLimit": job.max_attempts - 1,
            "activeDeadlineSeconds": job.timeout_seconds,
            "template": pod,
        },
    }


def _cron_job(
    name: str,
    job: OperationalJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> JsonObject:
    schedule = overlay.schedules.get(name) or _default_schedule()
    pod = _pod_spec(name, job, overlay, view, kind="operational-job")
    pod["spec"]["restartPolicy"] = "Never"
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": _metadata("operational-job", name, job.module, overlay),
        "spec": {
            "schedule": schedule.cron,
            "timeZone": schedule.timezone,
            "concurrencyPolicy": "Forbid",
            "startingDeadlineSeconds": schedule.starting_deadline_seconds,
            "successfulJobsHistoryLimit": 1,
            "failedJobsHistoryLimit": 3,
            "jobTemplate": {
                "spec": {
                    "activeDeadlineSeconds": schedule.timeout_seconds,
                    "backoffLimit": 2,
                    "template": pod,
                }
            },
        },
    }


def _default_schedule() -> Any:
    from d0.deployment.overlay import ScheduleSettings

    return ScheduleSettings(cron="0 2 * * *", starting_deadline_seconds=3600, timeout_seconds=3600)


def _network_policy(
    name: str,
    service: Service,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> JsonObject:
    ingress = _shared_network_ingress("service", name, service.networks, view, port=service.port)
    exposure = overlay.exposures.get(name)
    if (
        service.exposure is Exposure.PUBLIC
        and exposure is not None
        and exposure.enabled
        and overlay.trusted_proxies
    ):
        # NetworkPolicy sees the controller/node peer, not the original client in XFF.
        # Original-client authorization remains at Ingress and the Nginx real-IP layer.
        public_rule: JsonObject = {
            "from": [{"ipBlock": {"cidr": cidr}} for cidr in overlay.trusted_proxies]
        }
        if service.port is not None:
            public_rule["ports"] = [{"protocol": "TCP", "port": service.port}]
        ingress.append(public_rule)
    egress = _shared_network_egress("service", name, service, overlay, view)
    return _network_policy_document(
        "service", name, service.module, overlay, ingress, egress=egress
    )


def _job_network_policy(
    name: str,
    job: InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
    *,
    operational: bool,
) -> JsonObject:
    """Match Compose shared-network reachability and internal egress isolation."""

    kind = "operational-job" if operational else "job"
    ingress = _shared_network_ingress(kind, name, job.networks, view)
    egress = _shared_network_egress(kind, name, job, overlay, view)
    return _network_policy_document(kind, name, job.module, overlay, ingress, egress=egress)


def _shared_network_egress(
    target_kind: str,
    target_name: str,
    entry: Service | InitializationJob | OperationalJob,
    overlay: EnvironmentOverlay,
    view: CatalogView,
) -> list[JsonObject] | None:
    """Internal-only workloads get Compose-equivalent egress, plus explicit infrastructure."""

    if not all(view.networks[network].internal for network in entry.networks):
        return None
    destinations = _shared_network_peers(target_kind, target_name, entry.networks, view)
    rules: list[JsonObject] = []
    if destinations:
        rules.append({"to": destinations})
    rules.append(
        {
            "to": [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                    },
                    "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
                }
            ],
            "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
        }
    )
    has_waiters = bool(entry.dependencies.services or entry.dependencies.jobs)
    control_plane_enabled = any(
        view.networks[network].control_plane_access for network in entry.networks
    )
    if has_waiters and control_plane_enabled:
        rules.append(
            {
                "to": [{"ipBlock": {"cidr": cidr}} for cidr in overlay.control_plane_cidrs],
                "ports": [{"protocol": "TCP", "port": overlay.control_plane_port}],
            }
        )
    return rules


def _shared_network_ingress(
    target_kind: str,
    target_name: str,
    target_networks: tuple[str, ...],
    view: CatalogView,
    *,
    port: int | None = None,
) -> list[JsonObject]:
    sources = _shared_network_peers(target_kind, target_name, target_networks, view)
    if not sources:
        return []
    rule: JsonObject = {"from": sources}
    if port is not None:
        rule["ports"] = [{"protocol": "TCP", "port": port}]
    return [rule]


def _shared_network_peers(
    target_kind: str,
    target_name: str,
    target_networks: tuple[str, ...],
    view: CatalogView,
) -> list[JsonObject]:
    peers: list[JsonObject] = []
    entries: tuple[tuple[str, str, Service | InitializationJob | OperationalJob], ...] = (
        *(("service", name, entry) for name, entry in view.services.items()),
        *(("job", name, entry) for name, entry in view.jobs.items()),
        *(("operational-job", name, entry) for name, entry in view.operational_jobs.items()),
    )
    for source_kind, source_name, source in entries:
        if (source_kind, source_name) == (target_kind, target_name):
            continue
        if set(target_networks).intersection(source.networks):
            peers.append({"podSelector": {"matchLabels": {f"d0.dev/{source_kind}": source_name}}})
    return peers


def _network_policy_document(
    kind: str,
    name: str,
    module: str,
    overlay: EnvironmentOverlay,
    ingress: list[JsonObject],
    *,
    egress: list[JsonObject] | None = None,
) -> JsonObject:
    spec: JsonObject = {
        "podSelector": {"matchLabels": {f"d0.dev/{kind}": name}},
        "policyTypes": ["Ingress"] if egress is None else ["Ingress", "Egress"],
        "ingress": ingress,
    }
    if egress is not None:
        spec["egress"] = egress
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "NetworkPolicy",
        "metadata": _metadata(kind, name, module, overlay),
        "spec": spec,
    }


def _ingress(name: str, service: Service, overlay: EnvironmentOverlay) -> JsonObject | None:
    exposure = overlay.exposures.get(name)
    if service.exposure is not Exposure.PUBLIC or exposure is None or not exposure.enabled:
        return None
    hosts: list[str | None] = []
    for origin in overlay.public_origins:
        host = urlsplit(origin).hostname
        if host is None:
            continue
        try:
            ip_address(host)
        except ValueError:
            hosts.append(host)
        else:
            # Kubernetes Ingress rules reject IP literals; an omitted host matches them.
            hosts.append(None)
    if not hosts:
        return None
    rules: list[JsonObject] = []
    for host in hosts:
        rule: JsonObject = {
            "http": {
                "paths": [
                    {
                        "path": "/",
                        "pathType": "Prefix",
                        "backend": {
                            "service": {
                                "name": f"{overlay.release}-{name}",
                                "port": {"name": "application"},
                            }
                        },
                    }
                ]
            }
        }
        if host is not None:
            rule["host"] = host
        rules.append(rule)
    spec: JsonObject = {"ingressClassName": "nginx", "rules": rules}
    if overlay.tls.enabled:
        certificate = overlay.tls.certificate_secret
        if certificate is None:
            raise ValueError("enabled TLS requires an external certificate secret")
        tls_hosts = [host for host in hosts if host is not None]
        spec["tls"] = []
        if tls_hosts:
            spec["tls"].append({"hosts": tls_hosts, "secretName": certificate})
        if any(host is None for host in hosts):
            # A hostless TLS entry supplies the default certificate for IP-based rules.
            spec["tls"].append({"secretName": certificate})
    metadata = _metadata("service", name, service.module, overlay)
    metadata["annotations"] = {"d0.dev/tls-verify": _string(overlay.tls.verify)}
    if overlay.tls.enabled:
        metadata["annotations"]["nginx.ingress.kubernetes.io/backend-protocol"] = "HTTPS"
    if exposure.allowlist:
        metadata["annotations"]["nginx.ingress.kubernetes.io/whitelist-source-range"] = ",".join(
            exposure.allowlist
        )
    return {
        "apiVersion": "networking.k8s.io/v1",
        "kind": "Ingress",
        "metadata": metadata,
        "spec": spec,
    }
