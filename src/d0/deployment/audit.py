# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Fail-closed source, artifact, parity, and live production checks."""

from __future__ import annotations

import ipaddress
import json
import re
import subprocess
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import yaml
from pydantic import ValidationError

from d0.deployment.catalog import DeploymentCatalog, canonical_quantity
from d0.deployment.overlay import (
    EnvironmentOverlay,
    ProductionOverlay,
    load_catalog,
    load_overlay,
    validate_overlay,
)
from d0.deployment.render import HelmChart, render_compose, render_helm

JsonObject = dict[str, Any]


class CheckStatus(StrEnum):
    PASS = "PASS"  # noqa: S105 - report status, not a credential
    FAIL = "FAIL"
    NOT_RUN = "NOT_RUN"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: CheckStatus
    detail: str


@dataclass(frozen=True)
class CheckReport:
    results: tuple[CheckResult, ...]

    @property
    def failed(self) -> bool:
        return any(result.status is CheckStatus.FAIL for result in self.results)

    @property
    def status(self) -> CheckStatus:
        if self.failed:
            return CheckStatus.FAIL
        if any(result.status is CheckStatus.NOT_RUN for result in self.results):
            return CheckStatus.NOT_RUN
        return CheckStatus.PASS

    def as_text(self) -> str:
        lines = [f"{result.status} {result.name}: {result.detail}" for result in self.results]
        lines.append(f"{self.status} overall")
        return "\n".join(lines) + "\n"

    def as_json(self) -> str:
        return json.dumps(
            {
                "status": self.status,
                "checks": [
                    {"name": result.name, "status": result.status, "detail": result.detail}
                    for result in self.results
                ],
            },
            sort_keys=True,
        )


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""


class CommandRunner(Protocol):
    def run(self, command: list[str]) -> CommandResult | int: ...


class SubprocessRunner:
    """Capture nonsecret structured output without a shell; never report stderr/stdout."""

    def run(self, command: list[str]) -> CommandResult:
        completed = subprocess.run(  # noqa: S603 - fixed non-mutating argv, no shell
            command,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return CommandResult(completed.returncode, completed.stdout)


def validate_compose_artifact(
    catalog: DeploymentCatalog, overlay: EnvironmentOverlay, content: str
) -> list[str]:
    """Compare the complete actual Compose document with its single renderer."""

    source_errors = validate_overlay(overlay, catalog)
    if source_errors:
        return [f"source: {error}" for error in source_errors]
    try:
        document = yaml.safe_load(content)
    except yaml.YAMLError:
        return ["Compose artifact is not valid YAML"]
    if not isinstance(document, dict):
        return ["Compose artifact must be a mapping"]
    expected = yaml.safe_load(render_compose(catalog, overlay))
    errors: list[str] = []
    for path, reason in _exact_differences(expected, document):
        generic = f"Compose artifact differs at {path}: {reason}"
        classified = _compose_difference(path, reason)
        errors.append(classified)
        if classified != generic:
            errors.append(generic)
    return errors


def validate_helm_artifact(
    catalog: DeploymentCatalog, overlay: EnvironmentOverlay, chart: HelmChart | str
) -> list[str]:
    """Compare exact expected object inventory and contents, regardless of labels."""

    source_errors = validate_overlay(overlay, catalog)
    if source_errors:
        return [f"source: {error}" for error in source_errors]
    content = chart.manifest_yaml if isinstance(chart, HelmChart) else chart
    try:
        documents = [document for document in yaml.safe_load_all(content) if document is not None]
    except yaml.YAMLError:
        return ["Helm artifact is not valid YAML"]
    if any(not isinstance(document, dict) for document in documents):
        return ["Helm artifact must contain only mapping resources"]
    expected_documents = render_helm(catalog, overlay).documents()
    expected = {_resource_identity(document): document for document in expected_documents}
    actual: dict[tuple[str, str, str, str], JsonObject] = {}
    errors: list[str] = []
    for index, document in enumerate(documents):
        identity = _resource_identity(document)
        if not all(identity):
            errors.append(f"Helm resource at document {index} lacks complete apiVersion/kind/name")
            continue
        if identity in actual:
            errors.append(f"Helm duplicate resource {_safe_identity(identity)}")
            continue
        actual[identity] = document
    for identity, expected_document in expected.items():
        actual_document = actual.get(identity)
        if actual_document is None:
            if identity[1] == "NetworkPolicy":
                errors.append("Helm NetworkPolicies do not cover exactly the active services")
            else:
                errors.append(f"Helm missing expected resource {_safe_identity(identity)}")
            continue
        prefix = _resource_path(expected_document)
        for path, reason in _exact_differences(expected_document, actual_document):
            full_path = f"{prefix}.{path}"
            generic = f"Helm artifact differs at {full_path}: {reason}"
            classified = _helm_difference(expected_document, full_path, reason)
            errors.append(classified)
            if classified != generic:
                errors.append(generic)
    for identity in sorted(set(actual) - set(expected)):
        errors.append(f"Helm unexpected resource {_safe_identity(identity)}")
    return errors


def _resource_identity(document: JsonObject) -> tuple[str, str, str, str]:
    metadata = _mapping(document.get("metadata"))
    values = (
        document.get("apiVersion"),
        document.get("kind"),
        metadata.get("namespace", ""),
        metadata.get("name"),
    )
    return tuple(value if isinstance(value, str) else "" for value in values)  # type: ignore[return-value]


def _safe_identity(identity: tuple[str, str, str, str]) -> str:
    api_version, kind, namespace, name = (
        value if re.fullmatch(r"[A-Za-z0-9_./-]{1,253}", value) else "<invalid>"
        for value in identity
    )
    return f"{api_version} {kind} {namespace}/{name}"


def _resource_path(document: JsonObject) -> str:
    identity = _resource_identity(document)
    return f"{identity[1]}.{identity[3]}"


def _exact_differences(expected: object, actual: object, path: str = "") -> list[tuple[str, str]]:
    """Return safe paths/reasons only; never echo potentially sensitive values."""

    if isinstance(expected, dict) and isinstance(actual, dict):
        differences: list[tuple[str, str]] = []
        expected_keys = set(expected)
        actual_keys = set(actual)
        for key in sorted(expected_keys - actual_keys, key=str):
            differences.append((_child_path(path, key), "missing field"))
        for key in sorted(actual_keys - expected_keys, key=str):
            differences.append((_child_path(path, key), "unexpected field"))
        for key in sorted(expected_keys & actual_keys, key=str):
            differences.extend(
                _exact_differences(expected[key], actual[key], _child_path(path, key))
            )
        return differences
    if isinstance(expected, list) and isinstance(actual, list):
        differences = []
        common = min(len(expected), len(actual))
        for index in range(common):
            differences.extend(
                _exact_differences(expected[index], actual[index], f"{path}[{index}]")
            )
        for index in range(common, len(expected)):
            differences.append((f"{path}[{index}]", "missing item"))
        for index in range(common, len(actual)):
            differences.append((f"{path}[{index}]", "unexpected item"))
        return differences
    if type(expected) is not type(actual) or expected != actual:
        return [(path or "<document>", "value differs")]
    return []


def _child_path(path: str, key: object) -> str:
    safe_key = str(key) if re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", str(key)) else "<invalid-key>"
    return f"{path}.{safe_key}" if path else safe_key


def _compose_difference(path: str, reason: str) -> str:
    parts = path.split(".")
    service = parts[1] if len(parts) > 2 and parts[0] == "services" else None
    tail = ".".join(parts[2:]) if service is not None else ""
    legacy = None
    if service is not None:
        if tail.startswith("depends_on"):
            legacy = f"Compose {service}: dependency conditions differ"
        elif tail.startswith("deploy.resources"):
            legacy = f"Compose {service}: resource requests/limits differ"
        elif tail.startswith(
            ("privileged", "cap_add", "cap_drop", "security_opt", "user", "read_only")
        ):
            legacy = f"Compose {service}: least-privilege security context differs"
        elif tail.startswith("volumes"):
            legacy = (
                f"Compose {service}: bind/source mount is forbidden or "
                "retained/ephemeral mounts differ"
            )
        elif tail.startswith("ports"):
            legacy = f"Compose {service}: exposure host/port/target differs from overlay"
        elif tail.startswith("environment"):
            legacy = f"Compose {service}: configuration/health/secret environment differs"
        elif tail.startswith("secrets"):
            legacy = f"Compose {service}: key-specific external secret mounts differ"
        elif tail == "image":
            legacy = f"Compose {service}: image differs from overlay"
    return legacy or f"Compose artifact differs at {path}: {reason}"


def _helm_difference(document: JsonObject, path: str, reason: str) -> str:
    kind = str(document.get("kind"))
    name = next(
        (
            str(_labels(document)[label])
            for label in ("d0.dev/service", "d0.dev/job", "d0.dev/operational-job")
            if label in _labels(document)
        ),
        str(_mapping(document.get("metadata")).get("name", "resource")),
    )
    legacy = None
    if kind == "NetworkPolicy":
        legacy = f"Helm {name}: NetworkPolicy rules/CIDR policy differ"
    elif kind == "Ingress" and ".spec" in path:
        legacy = f"Helm {name}: Ingress hosts/backend/TLS differ"
    elif kind == "Ingress" and ".metadata.annotations" in path:
        legacy = f"Helm {name}: Ingress source allowlist differs"
    elif ".containers" in path and ".initContainers" not in path:
        if ".env" in path:
            legacy = f"Helm {name}: configuration/external secret semantics differ"
        elif ".securityContext" in path:
            legacy = f"Helm {name}: least-privilege security context differs"
        elif ".image" in path:
            legacy = f"Helm {name}: image differs"
        elif ".containers" in path:
            legacy = f"Helm {name}: expected exactly one main container"
    elif ".initContainers" in path:
        if ".image" in path:
            legacy = f"Helm {name}: dependency waiter image differs"
        elif ".securityContext" in path:
            legacy = f"Helm {name}: dependency waiter security context differs"
        elif ".command" in path:
            legacy = f"Helm {name}: namespaced dependency wait command differs"
    return legacy or f"Helm artifact differs at {path}: {reason}"


def semantic_parity(
    catalog: DeploymentCatalog,
    overlay: EnvironmentOverlay,
    compose_yaml: str,
    helm: HelmChart | str,
) -> list[str]:
    """Compare normalized meaning extracted from both actual artifact formats."""

    compose_errors = validate_compose_artifact(catalog, overlay, compose_yaml)
    helm_errors = validate_helm_artifact(catalog, overlay, helm)
    if compose_errors or helm_errors:
        return ["semantic parity requires valid Compose and Helm artifacts"]
    compose = yaml.safe_load(compose_yaml)
    helm_documents = (
        helm.documents()
        if isinstance(helm, HelmChart)
        else [doc for doc in yaml.safe_load_all(helm) if isinstance(doc, dict)]
    )
    compose_projection = _compose_projection(compose)
    helm_projection = _helm_projection(helm_documents, overlay.release, overlay.control_plane_cidrs)
    differences: list[str] = []
    for section in sorted(set(compose_projection) | set(helm_projection)):
        if compose_projection.get(section) != helm_projection.get(section):
            differences.append(f"Compose/Helm semantic drift in {section}")
    return differences


def _normalize_compose_resources(value: object) -> JsonObject | None:
    if value is None:
        return None
    resources = _mapping(value)
    reservations = _mapping(resources.get("reservations"))
    limits = _mapping(resources.get("limits"))
    return {
        "requests": {
            "cpu": canonical_quantity(str(reservations.get("cpus"))),
            "memory": canonical_quantity(str(reservations.get("memory")), memory=True),
        },
        "limits": {
            "cpu": canonical_quantity(str(limits.get("cpus"))),
            "memory": canonical_quantity(str(limits.get("memory")), memory=True),
        },
    }


def _normalize_kube_resources(value: object) -> JsonObject | None:
    if value is None:
        return None
    resources = _mapping(value)
    requests = _mapping(resources.get("requests"))
    limits = _mapping(resources.get("limits"))
    return {
        "requests": {
            "cpu": canonical_quantity(str(requests.get("cpu"))),
            "memory": canonical_quantity(str(requests.get("memory")), memory=True),
        },
        "limits": {
            "cpu": canonical_quantity(str(limits.get("cpu"))),
            "memory": canonical_quantity(str(limits.get("memory")), memory=True),
        },
    }


def _ingress_origin_host(origin: str) -> str | None:
    """Match Ingress rules: IP origins are hostless, DNS origins retain their host."""

    host = urlsplit(origin).hostname
    if host is None:
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host
    return None


def _compose_projection(document: JsonObject) -> JsonObject:
    projection = _empty_projection()
    secret_definitions = _mapping(document.get("secrets"))
    network_definitions = _mapping(document.get("networks"))
    for name, raw in _mapping(document.get("services")).items():
        service = _mapping(raw)
        labels = _mapping(service.get("labels"))
        kind = next(
            (key for key in ("service", "job", "operational-job") if f"d0.dev/{key}" in labels),
            "unknown",
        )
        projection["topology"][name] = kind
        projection["networks"][name] = list(_sequence(service.get("networks")))
        environment = {
            key: value.replace("$$", "$") if isinstance(value, str) else value
            for key, value in _mapping(service.get("environment")).items()
        }
        proxy_keys = ["D0_TRUSTED_PROXIES", "D0_TRUSTED_PROXY_COUNT"]
        if labels.get("d0.dev/exposure") == "management":
            proxy_keys.append("D0_EXPOSURE_ALLOWLIST")
        proxy_policy = {key: environment[key] for key in proxy_keys if key in environment}
        if proxy_policy:
            projection["proxyPolicy"][name] = proxy_policy
        if "healthcheck" in service:
            projection["health"][name] = {
                role.lower(): {
                    "command": json.loads(str(environment[f"D0_{role}_PROBE_COMMAND"])),
                    "intervalSeconds": int(str(environment[f"D0_{role}_PROBE_INTERVAL_SECONDS"])),
                    "timeoutSeconds": int(str(environment[f"D0_{role}_PROBE_TIMEOUT_SECONDS"])),
                    "retries": int(str(environment[f"D0_{role}_PROBE_RETRIES"])),
                    "startPeriodSeconds": int(
                        str(environment[f"D0_{role}_PROBE_START_PERIOD_SECONDS"])
                    ),
                }
                for role in ("STARTUP", "READINESS", "LIVENESS")
            }
        dependencies = _mapping(service.get("depends_on"))
        projection["dependencies"][name] = {
            "services": sorted(
                key
                for key, value in dependencies.items()
                if _mapping(value).get("condition") == "service_healthy"
            ),
            "jobs": sorted(
                key
                for key, value in dependencies.items()
                if _mapping(value).get("condition") == "service_completed_successfully"
            ),
        }
        if "ports" in service and labels.get("d0.dev/exposure") == "public":
            projection["exposure"].append(name)
            projection["exposurePolicy"][name] = {
                "origins": [
                    _ingress_origin_host(origin)
                    for origin in json.loads(str(environment["D0_PUBLIC_ORIGINS"]))
                ],
                "allowlist": json.loads(str(environment["D0_EXPOSURE_ALLOWLIST"])),
                "tls": environment.get("D0_TLS_ENABLED") == "true",
                "verify": environment.get("D0_TLS_VERIFY") == "true",
                "certificate": _mapping(secret_definitions.get("_d0_tls_certificate")).get("name")
                if environment.get("D0_TLS_ENABLED") == "true"
                else None,
            }
        projection["persistence"][name] = sorted(
            (
                {
                    "path": mount["path"],
                    "readOnly": mount["readOnly"],
                    "retained": mount["source"] is not None,
                }
                for mount in _compose_mounts(service.get("volumes"))
            ),
            key=lambda mount: str(mount["path"]),
        )
        projection["security"][name] = {
            "readOnly": service.get("read_only") is True,
            "noNewPrivileges": "no-new-privileges:true" in _sequence(service.get("security_opt")),
            "notPrivileged": service.get("privileged") is False,
            "dropAll": "ALL" in _sequence(service.get("cap_drop")),
            "user": service.get("user"),
        }
        projection["resources"][name] = _normalize_compose_resources(
            _mapping(service.get("deploy")).get("resources")
        )
        if "d0.dev/schedule" in labels:
            projection["schedules"][name] = labels.get("d0.dev/schedule")
        retention = {
            key: value for key, value in environment.items() if str(key).startswith("D0_RETENTION_")
        }
        if retention:
            projection["retention"][name] = retention
        projection["configuration"][name] = {
            key: value for key, value in environment.items() if not str(key).startswith("D0_")
        }
        references = []
        for raw_mount in _sequence(service.get("secrets")):
            mount = _mapping(raw_mount)
            alias = mount.get("source")
            if not isinstance(alias, str) or alias.startswith("_d0_tls_"):
                continue
            target = str(mount.get("target", ""))
            prefix = f"/run/secrets/{alias}/"
            references.append(
                {
                    "alias": alias,
                    "name": _mapping(secret_definitions.get(alias)).get("name"),
                    "key": target.removeprefix(prefix),
                }
            )
        projection["secretReferences"][name] = sorted(
            references, key=lambda reference: str(reference["alias"])
        )
    for name, kind in projection["topology"].items():
        sources = []
        target_networks = set(projection["networks"][name])
        for source, source_networks in projection["networks"].items():
            if source == name:
                continue
            if target_networks.intersection(source_networks):
                source_kind = projection["topology"][source]
                sources.append(f"d0.dev/{source_kind}={source}")
        if kind == "service" and name in projection["exposurePolicy"]:
            # Compose publishes through the host; these are the controller/node peers
            # trusted to supply forwarded clients, not the original-client allowlist.
            sources.extend(
                f"cidr={cidr}"
                for cidr in json.loads(
                    str(projection["proxyPolicy"].get(name, {}).get("D0_TRUSTED_PROXIES", "[]"))
                )
            )
        projection["networkAccess"][name] = sorted(sources)
        internal_only = all(
            _mapping(network_definitions.get(network)).get("internal") is True
            for network in target_networks
        )
        projection["networkEgress"][name] = {
            "destinations": sorted(source for source in sources if source.startswith("d0.dev/")),
            "dns": True,
            "external": not internal_only,
        }
    projection["exposure"].sort()
    return projection


def _empty_projection() -> JsonObject:
    return {
        "topology": {},
        "health": {},
        "dependencies": {},
        "exposure": [],
        "exposurePolicy": {},
        "persistence": {},
        "security": {},
        "resources": {},
        "schedules": {},
        "retention": {},
        "configuration": {},
        "secretReferences": {},
        "networks": {},
        "networkAccess": {},
        "networkEgress": {},
        "proxyPolicy": {},
    }


def _helm_projection(
    documents: list[JsonObject],
    release: str,
    control_plane_cidrs: tuple[str, ...] = ("10.96.0.1/32",),
) -> JsonObject:
    projection = _empty_projection()
    policy_specs: dict[str, JsonObject] = {}
    for document in documents:
        if document.get("kind") != "NetworkPolicy":
            continue
        labels = _labels(document)
        name = next(
            (
                labels.get(f"d0.dev/{entry}")
                for entry in ("service", "job", "operational-job")
                if labels.get(f"d0.dev/{entry}")
            ),
            None,
        )
        if isinstance(name, str):
            policy_specs[name] = _mapping(document.get("spec"))
    for document in documents:
        kind = document.get("kind")
        labels = _labels(document)
        name = next(
            (
                labels.get(f"d0.dev/{entry}")
                for entry in ("service", "job", "operational-job")
                if labels.get(f"d0.dev/{entry}")
            ),
            None,
        )
        if not isinstance(name, str):
            continue
        if kind == "NetworkPolicy":
            spec = _mapping(document.get("spec"))
            sources: list[str] = []
            for raw_rule in _sequence(spec.get("ingress")):
                rule = _mapping(raw_rule)
                for raw_source in _sequence(rule.get("from")):
                    source = _mapping(raw_source)
                    pod_selector = _mapping(_mapping(source.get("podSelector")).get("matchLabels"))
                    sources.extend(
                        f"{label}={value}" for label, value in sorted(pod_selector.items())
                    )
                    ip_block = _mapping(source.get("ipBlock"))
                    if ip_block.get("cidr") is not None:
                        sources.append(f"cidr={ip_block['cidr']}")
            projection["networkAccess"][name] = sorted(sources)
            continue
        if kind == "Ingress":
            projection["exposure"].append(name)
            spec = _mapping(document.get("spec"))
            annotations = _mapping(_mapping(document.get("metadata")).get("annotations"))
            source_ranges = annotations.get("nginx.ingress.kubernetes.io/whitelist-source-range")
            allowlist = (
                str(source_ranges).split(",")
                if isinstance(source_ranges, str) and source_ranges
                else ["0.0.0.0/0", "::/0"]
            )
            tls = _sequence(spec.get("tls"))
            projection["exposurePolicy"][name] = {
                "origins": [_mapping(rule).get("host") for rule in _sequence(spec.get("rules"))],
                "allowlist": allowlist,
                "tls": bool(tls),
                "verify": _mapping(_mapping(document.get("metadata")).get("annotations")).get(
                    "d0.dev/tls-verify"
                )
                == "true",
                "certificate": _mapping(tls[0]).get("secretName") if tls else None,
            }
            continue
        if kind not in {"Deployment", "StatefulSet", "Job", "CronJob"}:
            continue
        semantic_kind = (
            "service"
            if kind in {"Deployment", "StatefulSet"}
            else ("operational-job" if kind == "CronJob" else "job")
        )
        projection["topology"][name] = semantic_kind
        spec = _mapping(document.get("spec"))
        if kind == "CronJob":
            projection["schedules"][name] = spec.get("schedule")
            pod = _pod_template(_mapping(_mapping(spec.get("jobTemplate")).get("spec")))
        else:
            pod = _pod_template(spec)
        pod_spec = _mapping(pod.get("spec"))
        pod_metadata = _mapping(pod.get("metadata"))
        annotations = _mapping(pod_metadata.get("annotations"))
        projection["networks"][name] = _split_annotation(annotations.get("d0.dev/networks"))
        projection["dependencies"][name] = {
            "services": sorted(_split_annotation(annotations.get("d0.dev/depends-on-services"))),
            "jobs": sorted(_split_annotation(annotations.get("d0.dev/depends-on-jobs"))),
        }
        containers = _sequence(pod_spec.get("containers"))
        container = _mapping(containers[0]) if containers else {}
        probe_projections = {}
        for role, probe_name in (
            ("startup", "startupProbe"),
            ("readiness", "readinessProbe"),
            ("liveness", "livenessProbe"),
        ):
            probe = _mapping(container.get(probe_name))
            if probe:
                probe_projections[role] = {
                    "command": _mapping(probe.get("exec")).get("command"),
                    "intervalSeconds": probe.get("periodSeconds"),
                    "timeoutSeconds": probe.get("timeoutSeconds"),
                    "retries": probe.get("failureThreshold"),
                    "startPeriodSeconds": probe.get("initialDelaySeconds"),
                }
        if probe_projections:
            projection["health"][name] = probe_projections
        security = _mapping(container.get("securityContext"))
        projection["security"][name] = {
            "readOnly": security.get("readOnlyRootFilesystem") is True,
            "noNewPrivileges": security.get("allowPrivilegeEscalation") is False,
            "notPrivileged": security.get("allowPrivilegeEscalation") is False,
            "dropAll": "ALL" in _sequence(_mapping(security.get("capabilities")).get("drop")),
            "user": f"{security.get('runAsUser')}:{security.get('runAsGroup')}",
        }
        projection["resources"][name] = _normalize_kube_resources(container.get("resources"))
        environment = _sequence(container.get("env"))
        environment_values = {
            str(_mapping(item).get("name")): _mapping(item).get("value") for item in environment
        }
        proxy_keys = ["D0_TRUSTED_PROXIES", "D0_TRUSTED_PROXY_COUNT"]
        if _mapping(pod_metadata.get("labels")).get("d0.dev/exposure") == "management":
            proxy_keys.append("D0_EXPOSURE_ALLOWLIST")
        proxy_policy = {
            key: environment_values[key] for key in proxy_keys if key in environment_values
        }
        if proxy_policy:
            projection["proxyPolicy"][name] = proxy_policy
        retention = {
            str(_mapping(item).get("name")): _mapping(item).get("value")
            for item in environment
            if str(_mapping(item).get("name", "")).startswith("D0_RETENTION_")
        }
        if retention:
            projection["retention"][name] = retention
        projection["configuration"][name] = {
            str(_mapping(item).get("name")): _mapping(item).get("value")
            for item in environment
            if _mapping(item).get("value") is not None
            and not str(_mapping(item).get("name", "")).startswith("D0_")
        }
        secret_pairs = {
            str(_mapping(item).get("name")): _mapping(
                _mapping(_mapping(item).get("valueFrom")).get("secretKeyRef")
            )
            for item in environment
            if _mapping(_mapping(_mapping(item).get("valueFrom")).get("secretKeyRef"))
        }
        references = []
        for alias in _split_annotation(annotations.get("d0.dev/secret-references")):
            pair = secret_pairs.get(f"D0_SECRET_{alias.upper().replace('-', '_')}", {})
            references.append({"alias": alias, "name": pair.get("name"), "key": pair.get("key")})
        projection["secretReferences"][name] = sorted(
            references, key=lambda reference: str(reference["alias"])
        )
        pod_volumes = {
            str(_mapping(volume).get("name")): _mapping(volume)
            for volume in _sequence(pod_spec.get("volumes"))
        }
        projection["persistence"][name] = sorted(
            (
                {
                    "path": _mapping(mount).get("mountPath"),
                    "readOnly": _mapping(mount).get("readOnly") is True,
                    "retained": _helm_volume_retention(
                        pod_volumes.get(str(_mapping(mount).get("name")), {}),
                        release,
                        str(_mapping(mount).get("name")),
                    ),
                }
                for mount in _sequence(container.get("volumeMounts"))
                if _mapping(mount).get("name") != "tmp"
                and not str(_mapping(mount).get("name", "")).startswith(("secret-", "d0-tls-"))
            ),
            key=lambda mount: str(mount["path"]),
        )
    for name in projection["topology"]:
        policy = policy_specs.get(name, {})
        rules = [_mapping(rule) for rule in _sequence(policy.get("egress"))]
        isolated = "Egress" in _sequence(policy.get("policyTypes"))
        destinations: set[str] = set()
        dns = not isolated
        external = not isolated
        if not isolated:
            target_networks = set(projection["networks"][name])
            for source, source_networks in projection["networks"].items():
                if source != name and target_networks.intersection(source_networks):
                    source_kind = projection["topology"][source]
                    destinations.add(f"d0.dev/{source_kind}={source}")
        for rule in rules if isolated else []:
            peers = [_mapping(peer) for peer in _sequence(rule.get("to"))]
            if not peers:
                external = True
            for peer in peers:
                ip_block = _mapping(peer.get("ipBlock"))
                if ip_block:
                    if ip_block.get("cidr") not in control_plane_cidrs:
                        external = True
                    continue
                namespace_labels = _mapping(
                    _mapping(peer.get("namespaceSelector")).get("matchLabels")
                )
                pod_labels = _mapping(_mapping(peer.get("podSelector")).get("matchLabels"))
                if namespace_labels:
                    if (
                        namespace_labels.get("kubernetes.io/metadata.name") == "kube-system"
                        and pod_labels.get("k8s-app") == "kube-dns"
                    ):
                        dns = True
                    else:
                        external = True
                    continue
                if pod_labels:
                    destinations.update(f"{label}={value}" for label, value in pod_labels.items())
                else:
                    external = True
        projection["networkEgress"][name] = {
            "destinations": sorted(destinations),
            "dns": dns,
            "external": external,
        }
    projection["exposure"].sort()
    return projection


def check_production(
    catalog: DeploymentCatalog,
    overlay: EnvironmentOverlay,
    *,
    live: bool = False,
    runner: CommandRunner | None = None,
) -> CheckReport:
    """Run offline source/artifact checks and optionally non-mutating live evidence."""

    results: list[CheckResult] = []
    source_errors = (
        validate_overlay(overlay, catalog)
        if isinstance(overlay, ProductionOverlay)
        else ["production audit received a local overlay"]
    )
    results.append(_result("source-overlay", source_errors, "typed production source is valid"))
    compose_yaml = ""
    helm: HelmChart | None = None
    if not source_errors and isinstance(overlay, ProductionOverlay):
        compose_yaml = render_compose(catalog, overlay)
        helm = render_helm(catalog, overlay)
    compose_errors = (
        validate_compose_artifact(catalog, overlay, compose_yaml)
        if compose_yaml
        else ["not executed because source validation failed"]
    )
    results.append(
        _result("compose-artifact", compose_errors, "rendered Compose artifact is valid")
    )
    helm_errors = (
        validate_helm_artifact(catalog, overlay, helm)
        if helm is not None
        else ["not executed because source validation failed"]
    )
    results.append(_result("helm-artifact", helm_errors, "rendered Helm artifact is valid"))
    parity_errors = (
        semantic_parity(catalog, overlay, compose_yaml, helm)
        if compose_yaml and helm is not None
        else ["not executed because artifact validation failed"]
    )
    results.append(_result("semantic-parity", parity_errors, "Compose and Helm semantics match"))
    if not live:
        results.append(
            CheckResult(
                "live-cluster",
                CheckStatus.NOT_RUN,
                "non-mutating live evidence was not requested",
            )
        )
    else:
        command_runner = runner or SubprocessRunner()
        live_errors = (
            _live_cluster_errors(overlay, helm, command_runner)
            if helm is not None and isinstance(overlay, ProductionOverlay)
            else ["not executed because source validation failed"]
        )
        results.append(
            _result("live-cluster", live_errors, "live release and current workloads are healthy")
        )
    return CheckReport(tuple(results))


def _live_cluster_errors(
    overlay: ProductionOverlay, chart: HelmChart, runner: CommandRunner
) -> list[str]:
    commands = {
        "helm": [
            "helm",
            "status",
            overlay.release,
            "--namespace",
            overlay.namespace,
            "--output=json",
        ],
        "kubectl": [
            "kubectl",
            "get",
            "deployments,statefulsets,jobs,cronjobs,pods",
            "--namespace",
            overlay.namespace,
            "--output=json",
        ],
    }
    payloads: dict[str, object] = {}
    errors: list[str] = []
    for name, command in commands.items():
        try:
            outcome = runner.run(command)
        except OSError:
            errors.append(f"non-mutating command unavailable: {command[0]}")
            continue
        if not isinstance(outcome, CommandResult):
            errors.append(f"structured live output unavailable: {name}")
            continue
        if outcome.returncode != 0:
            errors.append(f"non-mutating command failed: {command[0]}")
            continue
        try:
            payloads[name] = json.loads(outcome.stdout)
        except (json.JSONDecodeError, UnicodeError):
            errors.append(f"invalid structured live output: {name}")
    helm_payload = payloads.get("helm")
    if helm_payload is not None:
        if not isinstance(helm_payload, dict):
            errors.append("Helm release evidence must be an object")
        else:
            info = _mapping(helm_payload.get("info"))
            if helm_payload.get("name") != overlay.release:
                errors.append("Helm release name differs")
            if helm_payload.get("namespace") != overlay.namespace:
                errors.append("Helm release namespace differs")
            if info.get("status") != "deployed":
                errors.append("Helm release is not deployed")
    kubectl_payload = payloads.get("kubectl")
    if kubectl_payload is not None:
        if not isinstance(kubectl_payload, dict) or not isinstance(
            kubectl_payload.get("items"), list
        ):
            errors.append("Kubernetes workload evidence must be a List")
        else:
            errors.extend(_live_kubernetes_errors(chart.documents(), kubectl_payload["items"]))
    return errors


def _live_kubernetes_errors(expected_documents: list[JsonObject], items: list[object]) -> list[str]:
    if any(not isinstance(item, dict) for item in items):
        return ["Kubernetes workload evidence contains a non-object item"]
    documents = [item for item in items if isinstance(item, dict)]
    expected = {
        (str(document.get("kind")), str(_mapping(document.get("metadata")).get("name"))): document
        for document in expected_documents
        if document.get("kind") in {"Deployment", "StatefulSet", "Job", "CronJob"}
    }
    actual: dict[tuple[str, str], JsonObject] = {}
    errors: list[str] = []
    for document in documents:
        if document.get("kind") not in {"Deployment", "StatefulSet", "Job", "CronJob"}:
            continue
        identity = (
            str(document.get("kind")),
            str(_mapping(document.get("metadata")).get("name")),
        )
        if identity in actual:
            errors.append(f"live duplicate workload: {identity[0]} {identity[1]}")
            continue
        actual[identity] = document
    runtime_jobs: dict[str, JsonObject] = {}
    successful_job_pods = _successful_job_pod_names(documents)
    expected_cron_names = {name for kind, name in expected if kind == "CronJob"}
    for identity in sorted(set(actual) - set(expected)):
        kind, name = identity
        document = actual[identity]
        if kind == "Job" and _owned_by(document, "CronJob", expected_cron_names):
            runtime_jobs[name] = document
            continue
        errors.append(f"live unexpected or obsolete workload: {kind} {name}")
    for identity in sorted(set(expected) - set(actual)):
        errors.append(f"live missing workload: {identity[0]} {identity[1]}")

    successfully_completed_jobs = {
        name
        for (kind, name), document in actual.items()
        if kind == "Job"
        and _integer(_mapping(document.get("status")).get("succeeded")) >= 1
        and _integer(_mapping(document.get("status")).get("active")) == 0
        and not _condition_true(_mapping(document.get("status")), "Failed")
    }
    for identity, expected_document in expected.items():
        actual_document = actual.get(identity)
        if actual_document is None:
            continue
        kind, name = identity
        errors.extend(
            _live_container_identity_errors(
                f"{kind} {name}",
                _workload_pod_template(expected_document),
                _workload_pod_template(actual_document),
            )
        )
        if kind in {"Deployment", "StatefulSet"}:
            errors.extend(_live_rollout_errors(kind, name, expected_document, actual_document))
        elif kind == "Job":
            errors.extend(
                _live_job_errors(
                    "initialization", name, expected_document, actual_document, successful_job_pods
                )
            )
    for name, document in runtime_jobs.items():
        status = _mapping(document.get("status"))
        cron_name = _owner_name(document, "CronJob", expected_cron_names)
        expected_cron = expected.get(("CronJob", str(cron_name)))
        if expected_cron is not None:
            errors.extend(
                _live_container_identity_errors(
                    f"Job {name}",
                    _workload_pod_template(expected_cron),
                    _workload_pod_template(document),
                )
            )
            errors.extend(
                _live_job_errors("operational", name, expected_cron, document, successful_job_pods)
            )
        elif _integer(status.get("succeeded")) < 1 or _integer(status.get("active")) != 0:
            errors.append(f"live operational Job has no current successful run: {name}")

    expected_pods = _expected_pod_templates(expected)
    errors.extend(
        _live_pod_errors(
            documents, expected, expected_pods, runtime_jobs, successfully_completed_jobs
        )
    )
    return errors


def _successful_job_pod_names(documents: list[JsonObject]) -> set[str]:
    names: set[str] = set()
    for pod in documents:
        if pod.get("kind") != "Pod" or _mapping(pod.get("status")).get("phase") != "Succeeded":
            continue
        for owner in _sequence(_mapping(pod.get("metadata")).get("ownerReferences")):
            if _mapping(owner).get("kind") != "Job":
                continue
            name = _mapping(owner).get("name")
            if isinstance(name, str):
                names.add(name)
    return names


def _live_job_errors(
    job_kind: str,
    name: str,
    expected: JsonObject,
    actual: JsonObject,
    successful_job_pods: set[str],
) -> list[str]:
    status = _mapping(actual.get("status"))
    succeeded = _integer(status.get("succeeded"))
    active = _integer(status.get("active"))
    failed = _integer(status.get("failed"))
    expected_backoff = _integer(_workload_job_spec(expected).get("backoffLimit"))
    actual_backoff = _integer(_workload_job_spec(actual).get("backoffLimit"), -1)
    errors: list[str] = []
    if actual_backoff != expected_backoff:
        errors.append(f"live {job_kind} Job {name}: configured retry bound differs")
    if active != 0:
        errors.append(f"live {job_kind} Job is still active: {name}")
    if succeeded < 1:
        errors.append(f"live {job_kind} Job has no successful completion: {name}")
    else:
        if name not in successful_job_pods:
            errors.append(f"live {job_kind} Job has no current successful Pod: {name}")
        if failed > expected_backoff:
            errors.append(f"live {job_kind} Job exceeds its bounded retry history: {name}")
    if min(succeeded, active, failed) < 0:
        errors.append(f"live {job_kind} Job has invalid status counters: {name}")
    if _condition_true(status, "Failed"):
        errors.append(f"live {job_kind} Job has a current Failed condition: {name}")
    return errors


def _live_rollout_errors(
    kind: str, name: str, expected: JsonObject, actual: JsonObject
) -> list[str]:
    errors: list[str] = []
    spec = _mapping(expected.get("spec"))
    status = _mapping(actual.get("status"))
    replicas = _integer(spec.get("replicas"), 1)
    if _integer(_mapping(actual.get("spec")).get("replicas"), -1) != replicas:
        errors.append(f"live {kind} {name}: desired replicas differ")
    for field in ("readyReplicas", "availableReplicas", "updatedReplicas"):
        if _integer(status.get(field)) != replicas:
            errors.append(f"live {kind} {name}: {field} is not {replicas}")
    if kind == "StatefulSet" and _integer(status.get("currentReplicas")) != replicas:
        errors.append(f"live StatefulSet {name}: currentReplicas is not {replicas}")
    generation = _integer(_mapping(actual.get("metadata")).get("generation"), 1)
    if _integer(status.get("observedGeneration")) < generation:
        errors.append(f"live {kind} {name}: current generation is not observed")
    if kind == "Deployment" and not _condition_true(status, "Available"):
        errors.append(f"live Deployment {name}: Available condition is not true")
    if kind == "StatefulSet" and status.get("currentRevision") != status.get("updateRevision"):
        errors.append(f"live StatefulSet {name}: obsolete revision is still current")
    return errors


def _workload_job_spec(document: JsonObject) -> JsonObject:
    spec = _mapping(document.get("spec"))
    if document.get("kind") == "CronJob":
        return _mapping(_mapping(spec.get("jobTemplate")).get("spec"))
    return spec


def _workload_pod_template(document: JsonObject) -> JsonObject:
    return _pod_template(_workload_job_spec(document))


def _expected_pod_templates(
    expected: dict[tuple[str, str], JsonObject],
) -> dict[tuple[str, str], JsonObject]:
    templates: dict[tuple[str, str], JsonObject] = {}
    for (kind, _name), document in expected.items():
        pod = _workload_pod_template(document)
        semantic_kind = {
            "Deployment": "service",
            "StatefulSet": "service",
            "Job": "job",
            "CronJob": "operational-job",
        }[kind]
        labels = _labels(pod)
        semantic_name = labels.get(f"d0.dev/{semantic_kind}")
        if isinstance(semantic_name, str):
            templates[(semantic_kind, semantic_name)] = pod
    return templates


def _live_pod_errors(
    documents: list[JsonObject],
    expected: dict[tuple[str, str], JsonObject],
    expected_pods: dict[tuple[str, str], JsonObject],
    runtime_jobs: dict[str, JsonObject],
    successfully_completed_jobs: set[str],
) -> list[str]:
    errors: list[str] = []
    service_pods: dict[str, int] = {}
    for pod in (document for document in documents if document.get("kind") == "Pod"):
        labels = _labels(pod)
        identity = next(
            (
                (kind, str(labels[f"d0.dev/{kind}"]))
                for kind in ("service", "job", "operational-job")
                if isinstance(labels.get(f"d0.dev/{kind}"), str)
            ),
            None,
        )
        if identity is None:
            continue
        name = _mapping(pod.get("metadata")).get("name")
        expected_pod = expected_pods.get(identity)
        if expected_pod is None:
            errors.append(f"live unexpected d0 Pod: {name}")
            continue
        kind, semantic_name = identity
        owner_name: str | None = None
        statefulset: JsonObject | None = None
        if kind == "service":
            service_pods[semantic_name] = service_pods.get(semantic_name, 0) + 1
            statefulset_names = {name for kind, name in expected if kind == "StatefulSet"}
            statefulset_name = _owner_name(pod, "StatefulSet", statefulset_names)
            candidate = (
                expected.get(("StatefulSet", statefulset_name))
                if statefulset_name is not None
                else None
            )
            if (
                candidate is not None
                and _labels(_workload_pod_template(candidate)).get("d0.dev/service")
                == semantic_name
            ):
                statefulset = candidate
        elif kind == "job":
            expected_job_names = {name for job_kind, name in expected if job_kind == "Job"}
            owner_name = _owner_name(pod, "Job", expected_job_names)
            if owner_name is None:
                errors.append(f"live initialization Pod has an obsolete owner: {name}")
        else:
            owner_name = _owner_name(pod, "Job", set(runtime_jobs))
            if owner_name is None:
                errors.append(f"live operational Pod has an unexpected owner: {name}")
        errors.extend(
            _live_container_identity_errors(str(name), expected_pod, pod, statefulset=statefulset)
        )
        historical_failure = (
            kind != "service"
            and _mapping(pod.get("status")).get("phase") == "Failed"
            and owner_name in successfully_completed_jobs
        )
        errors.extend(
            _live_pod_health_errors(str(name), kind, pod, historical_failure=historical_failure)
        )
    for (kind, name), document in expected.items():
        if kind not in {"Deployment", "StatefulSet"}:
            continue
        labels = _labels(_pod_template(_mapping(document.get("spec"))))
        service_name = labels.get("d0.dev/service")
        if not isinstance(service_name, str):
            continue
        desired = _integer(_mapping(document.get("spec")).get("replicas"), 1)
        if service_pods.get(service_name, 0) != desired:
            errors.append(f"live {kind} {name}: expected {desired} current service Pods")
    return errors


def _live_container_identity_errors(
    name: str,
    expected: JsonObject,
    actual: JsonObject,
    *,
    statefulset: JsonObject | None = None,
) -> list[str]:
    expected_spec = _mapping(expected.get("spec"))
    actual_spec = _mapping(actual.get("spec"))
    if statefulset is not None and actual.get("kind") == "Pod":
        actual_spec = dict(actual_spec)
        pod_name = _mapping(actual.get("metadata")).get("name")
        governing_service = _mapping(statefulset.get("spec")).get("serviceName")
        if (
            "hostname" not in expected_spec
            and isinstance(pod_name, str)
            and bool(pod_name)
            and actual_spec.get("hostname") == pod_name
        ):
            actual_spec.pop("hostname")
        if (
            "subdomain" not in expected_spec
            and isinstance(governing_service, str)
            and actual_spec.get("subdomain") == governing_service
        ):
            actual_spec.pop("subdomain")
    expected_annotations = _mapping(_mapping(expected.get("metadata")).get("annotations"))
    actual_annotations = _mapping(_mapping(actual.get("metadata")).get("annotations"))
    expected_digest = expected_annotations.get("d0.dev/pod-config-digest")
    errors: list[str] = []
    if (
        not isinstance(expected_digest, str)
        or actual_annotations.get("d0.dev/pod-config-digest") != expected_digest
    ):
        errors.append(f"live Pod {name}: pod configuration fingerprint differs")
    for section in ("labels", "annotations"):
        expected_metadata = _mapping(_mapping(expected.get("metadata")).get(section))
        actual_metadata = _mapping(_mapping(actual.get("metadata")).get(section))
        for key, value in expected_metadata.items():
            if key == "d0.dev/pod-config-digest":
                continue
            if actual_metadata.get(key) != value:
                errors.append(
                    f"live Pod {name}: renderer-owned metadata differs at metadata.{section}.{key}"
                )
    normalized_expected = _normalize_live_pod_spec(expected_spec, expected_spec)
    normalized_actual = _normalize_live_pod_spec(
        expected_spec, actual_spec, live_pod=actual.get("kind") == "Pod"
    )
    differences = _exact_differences(normalized_expected, normalized_actual, "spec")
    if differences:
        detail = ", ".join(f"{path}: {reason}" for path, reason in differences[:8])
        errors.append(f"live Pod {name}: renderer-owned Pod contract differs ({detail})")
    for field in ("initContainers", "containers"):
        expected_containers = [
            _mapping(container) for container in _sequence(expected_spec.get(field))
        ]
        actual_containers = [_mapping(container) for container in _sequence(actual_spec.get(field))]
        expected_images = [
            (str(container.get("name")), container.get("image"))
            for container in expected_containers
        ]
        actual_images = [
            (str(container.get("name")), container.get("image")) for container in actual_containers
        ]
        if actual_images != expected_images:
            errors.append(f"live Pod {name}: {field} identities/images differ")
        expected_environment = [container.get("env", []) for container in expected_containers]
        actual_environment = [container.get("env", []) for container in actual_containers]
        if actual_environment != expected_environment:
            errors.append(
                f"live Pod {name}: {field} configuration/environment or secret references differ"
            )
        if actual.get("kind") == "Pod":
            status_field = (
                "initContainerStatuses" if field == "initContainers" else "containerStatuses"
            )
            actual_status_names = [
                _mapping(status).get("name")
                for status in _sequence(_mapping(actual.get("status")).get(status_field))
            ]
            if actual_status_names != [container_name for container_name, _ in expected_images]:
                errors.append(f"live Pod {name}: {status_field} are incomplete or reordered")
    return errors


def _normalize_live_pod_spec(
    expected: object, actual: object, path: str = "spec", *, live_pod: bool = False
) -> object:
    """Remove only exact API defaults/admission artifacts, never renderer-owned drift."""

    if isinstance(expected, dict) and isinstance(actual, dict):
        normalized: dict[object, object] = {}
        for key, value in actual.items():
            child = _child_path(path, key)
            if key in expected:
                normalized[key] = _normalize_live_pod_spec(
                    expected[key], value, child, live_pod=live_pod
                )
            elif not _is_kubernetes_pod_default(path, key, value, actual, live_pod=live_pod):
                normalized[key] = value
        for key, value in expected.items():
            if key not in actual and _is_omitted_kubernetes_default(path, key, value):
                normalized[key] = value
        return normalized
    if isinstance(expected, list) and isinstance(actual, list):
        values = list(actual)
        if live_pod and path == "spec.volumes":
            expected_names = {
                _mapping(value).get("name") for value in expected if isinstance(value, dict)
            }
            values = [
                value
                for value in values
                if not _is_admitted_token_volume(value)
                or _mapping(value).get("name") in expected_names
            ]
        elif live_pod and re.fullmatch(
            r"spec\.(?:initContainers|containers)\[\d+\]\.volumeMounts", path
        ):
            values = [value for value in values if not _is_admitted_token_mount(value)]
        elif live_pod and path == "spec.tolerations":
            values = [value for value in values if not _is_default_toleration(value)]
        return [
            _normalize_live_pod_spec(
                expected[index] if index < len(expected) else None,
                value,
                f"{path}[{index}]",
                live_pod=live_pod,
            )
            for index, value in enumerate(values)
        ]
    if isinstance(actual, str):
        resource = re.fullmatch(
            r"spec\.(?:initContainers|containers)\[\d+\]\.resources\."
            r"(?:requests|limits)\.(cpu|memory)",
            path,
        )
        memory = bool(resource and resource.group(1) == "memory") or bool(
            re.fullmatch(r"spec\.volumes\[\d+\]\.emptyDir\.sizeLimit", path)
        )
        if resource or memory:
            try:
                return canonical_quantity(actual, memory=memory)
            except ValueError:
                return actual
    return actual


def _is_omitted_kubernetes_default(path: str, key: object, expected: object) -> bool:
    """Accept only zero/empty values whose omission has identical API semantics."""

    if path == "spec" and key == "initContainers":
        return expected == []
    if re.fullmatch(r"spec\.(?:initContainers|containers)\[\d+\]", path) and key == "env":
        return expected == []
    if re.fullmatch(
        r"spec\.(?:initContainers|containers)\[\d+\]\."
        r"(?:startupProbe|readinessProbe|livenessProbe)",
        path,
    ):
        # Other rendered probe numerics are >=1; only initialDelaySeconds can default to zero.
        return key == "initialDelaySeconds" and type(expected) is int and expected == 0
    return False


def _is_kubernetes_pod_default(
    path: str,
    key: object,
    value: object,
    actual: dict[object, object],
    *,
    live_pod: bool,
) -> bool:
    if path == "spec":
        if key == "nodeName":
            return live_pod and isinstance(value, str) and bool(value)
        if key == "serviceAccount":
            return value == actual.get("serviceAccountName")
        if key == "tolerations":
            return (
                live_pod
                and isinstance(value, list)
                and bool(value)
                and all(_is_default_toleration(item) for item in value)
            )
        defaults = {
            "dnsPolicy": "ClusterFirst",
            "schedulerName": "default-scheduler",
            "priority": 0,
            "preemptionPolicy": "PreemptLowerPriority",
            "enableServiceLinks": True,
        }
        return key in defaults and value == defaults[key]
    if re.fullmatch(r"spec\.(?:initContainers|containers)\[\d+\]", path):
        if key == "resources":
            return value == {}
        return (
            key
            in {
                "terminationMessagePath": "/dev/termination-log",
                "terminationMessagePolicy": "File",
            }
            and value
            == {
                "terminationMessagePath": "/dev/termination-log",
                "terminationMessagePolicy": "File",
            }[key]
        )
    if re.fullmatch(r"spec\.(?:initContainers|containers)\[\d+\]\.ports\[\d+\]", path):
        return key == "protocol" and value == "TCP"
    if re.fullmatch(
        r"spec\.(?:initContainers|containers)\[\d+\]\."
        r"(?:startupProbe|readinessProbe|livenessProbe)",
        path,
    ):
        return key == "successThreshold" and value == 1
    if path == "spec.securityContext" or re.fullmatch(
        r"spec\.(?:initContainers|containers)\[\d+\]\.securityContext", path
    ):
        return (key == "seccompProfile" and value == {"type": "RuntimeDefault"}) or (
            path != "spec.securityContext" and key == "procMount" and value == "Default"
        )
    return False


def _is_admitted_token_volume(value: object) -> bool:
    volume = _mapping(value)
    name = volume.get("name")
    projected = _mapping(volume.get("projected"))
    sources = [_mapping(source) for source in _sequence(projected.get("sources"))]
    if (
        not isinstance(name, str)
        or re.fullmatch(r"kube-api-access-[a-z0-9]+", name) is None
        or set(volume) != {"name", "projected"}
        or not set(projected).issubset({"sources", "defaultMode"})
        or projected.get("defaultMode", 420) != 420
        or len(sources) != 3
    ):
        return False
    token = _mapping(sources[0].get("serviceAccountToken"))
    config_map = _mapping(sources[1].get("configMap"))
    downward_api = _mapping(sources[2].get("downwardAPI"))
    return (
        set(sources[0]) == {"serviceAccountToken"}
        and set(token) == {"expirationSeconds", "path"}
        and _integer(token.get("expirationSeconds"), -1) > 0
        and token.get("path") == "token"
        and set(sources[1]) == {"configMap"}
        and config_map.get("name") == "kube-root-ca.crt"
        and config_map.get("items") == [{"key": "ca.crt", "path": "ca.crt"}]
        and set(config_map).issubset({"name", "items"})
        and set(sources[2]) == {"downwardAPI"}
        and set(downward_api) == {"items"}
        and downward_api.get("items")
        in (
            [
                {
                    "path": "namespace",
                    "fieldRef": {"apiVersion": "v1", "fieldPath": "metadata.namespace"},
                }
            ],
            [{"path": "namespace", "fieldRef": {"fieldPath": "metadata.namespace"}}],
        )
    )


def _is_admitted_token_mount(value: object) -> bool:
    mount = _mapping(value)
    name = mount.get("name")
    return (
        isinstance(name, str)
        and re.fullmatch(r"kube-api-access-[a-z0-9]+", name) is not None
        and set(mount) == {"name", "mountPath", "readOnly"}
        and mount.get("mountPath") == "/var/run/secrets/kubernetes.io/serviceaccount"
        and mount.get("readOnly") is True
    )


def _is_default_toleration(value: object) -> bool:
    toleration = _mapping(value)
    return (
        toleration.get("key") in {"node.kubernetes.io/not-ready", "node.kubernetes.io/unreachable"}
        and toleration.get("operator") == "Exists"
        and toleration.get("effect") == "NoExecute"
        and toleration.get("tolerationSeconds") == 300
        and set(toleration) == {"key", "operator", "effect", "tolerationSeconds"}
    )


def _live_pod_health_errors(
    name: str, kind: str, pod: JsonObject, *, historical_failure: bool = False
) -> list[str]:
    errors: list[str] = []
    status = _mapping(pod.get("status"))
    phase = status.get("phase")
    allowed_phases = (
        {"Failed"}
        if historical_failure
        else (
            {"Succeeded"}
            if kind == "job"
            else ({"Running"} if kind == "service" else {"Running", "Succeeded"})
        )
    )
    if phase not in allowed_phases:
        errors.append(f"live Pod {name}: unhealthy phase")
    if _mapping(pod.get("metadata")).get("deletionTimestamp") is not None:
        errors.append(f"live Pod {name}: deletion is in progress")
    if historical_failure:
        return errors
    if phase == "Running" and not _condition_true(status, "Ready"):
        errors.append(f"live Pod {name}: Ready condition is not true")
    if phase == "Running" and not _sequence(status.get("containerStatuses")):
        errors.append(f"live Pod {name}: main container statuses are missing")
    for status_field in ("initContainerStatuses", "containerStatuses"):
        for raw_container in _sequence(status.get(status_field)):
            container = _mapping(raw_container)
            state = _mapping(container.get("state"))
            terminated = _mapping(state.get("terminated"))
            if phase == "Running" and status_field == "containerStatuses":
                if container.get("ready") is not True or not _mapping(state.get("running")):
                    errors.append(f"live Pod {name}: a main container is not ready/running")
            elif (status_field == "initContainerStatuses" or phase == "Succeeded") and _integer(
                terminated.get("exitCode"), -1
            ) != 0:
                errors.append(f"live Pod {name}: a container did not complete successfully")
    return errors


def _owner_name(document: JsonObject, kind: str, names: set[str]) -> str | None:
    return next(
        (
            str(owner_name)
            for owner in _sequence(_mapping(document.get("metadata")).get("ownerReferences"))
            if _mapping(owner).get("kind") == kind
            and isinstance((owner_name := _mapping(owner).get("name")), str)
            and owner_name in names
        ),
        None,
    )


def _owned_by(document: JsonObject, kind: str, names: set[str]) -> bool:
    return _owner_name(document, kind, names) is not None


def _condition_true(status: JsonObject, condition_type: str) -> bool:
    return any(
        _mapping(condition).get("type") == condition_type
        and _mapping(condition).get("status") == "True"
        for condition in _sequence(status.get("conditions"))
    )


def _integer(value: object, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def check_production_paths(
    catalog_path: Path,
    overlay_path: Path,
    *,
    live: bool = False,
    runner: CommandRunner | None = None,
) -> CheckReport:
    """Path-based CLI boundary that reports malformed input without echoing values."""

    try:
        catalog = load_catalog(catalog_path)
        overlay = load_overlay(overlay_path, expected="production")
    except (OSError, yaml.YAMLError, ValueError, ValidationError) as error:
        detail = _safe_error(error)
        return CheckReport(
            (
                CheckResult("source-overlay", CheckStatus.FAIL, detail),
                CheckResult("compose-artifact", CheckStatus.NOT_RUN, "source validation failed"),
                CheckResult("helm-artifact", CheckStatus.NOT_RUN, "source validation failed"),
                CheckResult("semantic-parity", CheckStatus.NOT_RUN, "source validation failed"),
                CheckResult("live-cluster", CheckStatus.NOT_RUN, "source validation failed"),
            )
        )
    return check_production(catalog, overlay, live=live, runner=runner)


def _safe_error(error: Exception) -> str:
    if isinstance(error, ValidationError):
        messages = []
        for item in error.errors()[:10]:
            location = ".".join(str(part) for part in item.get("loc", ()))
            message = str(item.get("msg", "invalid value"))
            messages.append(f"{location}: {message}" if location else message)
        return "; ".join(messages) or "invalid typed input"
    if isinstance(error, OSError):
        return "input file could not be read"
    if isinstance(error, yaml.YAMLError):
        return "invalid YAML input"
    # Value errors raised by this package contain paths/labels, never secret values.
    return str(error)


def _result(name: str, errors: list[str], success: str) -> CheckResult:
    if errors:
        return CheckResult(name, CheckStatus.FAIL, "; ".join(errors[:20]))
    return CheckResult(name, CheckStatus.PASS, success)


def _pod_template(spec: JsonObject) -> JsonObject:
    return _mapping(spec.get("template"))


def _compose_mounts(value: object) -> list[JsonObject]:
    mounts: list[JsonObject] = []
    for raw in _sequence(value):
        if isinstance(raw, str):
            parts = raw.split(":")
            source = parts[0] if len(parts) in {2, 3} and parts[0] else None
            path = parts[1] if len(parts) in {2, 3} else None
            read_only = len(parts) == 3 and parts[2] == "ro"
        elif isinstance(raw, dict):
            source = raw.get("source") if isinstance(raw.get("source"), str) else None
            path = raw.get("target")
            read_only = raw.get("read_only") is True
        else:
            source, path, read_only = None, None, False
        mounts.append({"source": source, "path": path, "readOnly": read_only})
    return mounts


def _helm_volume_retention(volume: JsonObject, release: str, name: str) -> bool | None:
    claim = _mapping(volume.get("persistentVolumeClaim"))
    if claim:
        return claim.get("claimName") == f"{release}-{name}"
    if "emptyDir" in volume:
        return False
    return None


def _mapping(value: object) -> JsonObject:
    return value if isinstance(value, dict) else {}


def _sequence(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _labels(document: JsonObject) -> JsonObject:
    return _mapping(_mapping(document.get("metadata")).get("labels"))


def _split_annotation(value: object) -> list[str]:
    return [entry for entry in str(value or "").split(",") if entry]
