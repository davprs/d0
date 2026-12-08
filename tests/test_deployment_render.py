# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Actual Compose/Helm artifact, runtime-parser, parity, and drift tests."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from d0.deployment import (
    DeploymentCatalog,
    LocalOverlay,
    ProductionOverlay,
    SecretReference,
    VolumeMount,
    render_compose,
    render_helm,
    semantic_parity,
    validate_compose_artifact,
    validate_helm_artifact,
)


def documents(chart: Any, kind: str) -> list[dict[str, Any]]:
    return [document for document in chart.documents() if document.get("kind") == kind]


def named(documents: list[dict[str, Any]], label: str, name: str) -> dict[str, Any]:
    return next(
        document for document in documents if document["metadata"]["labels"].get(label) == name
    )


def test_actual_production_artifacts_pass_validation_and_semantic_parity(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose = render_compose(catalog, production_overlay)
    chart = render_helm(catalog, production_overlay)
    assert compose.startswith("---\n")
    assert validate_compose_artifact(catalog, production_overlay, compose) == []
    assert validate_helm_artifact(catalog, production_overlay, chart) == []
    assert semantic_parity(catalog, production_overlay, compose, chart) == []


def test_nonretained_mounts_are_ephemeral_and_included_in_semantic_parity(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    volumes = catalog.volumes.copy()
    volumes["database-data"] = volumes["database-data"].model_copy(update={"retained": False})
    ephemeral_catalog = catalog.model_copy(update={"volumes": volumes})
    overlay = production_overlay.model_copy(update={"volume_sizes": {}})
    compose_yaml = render_compose(ephemeral_catalog, overlay)
    compose = yaml.safe_load(compose_yaml)
    mount = compose["services"]["database"]["volumes"][0]
    assert compose["volumes"] == {}
    assert "source" not in mount
    assert mount == {
        "type": "volume",
        "target": "/var/lib/database",
        "read_only": False,
    }
    chart = render_helm(ephemeral_catalog, overlay)
    database = named(documents(chart, "StatefulSet"), "d0.dev/service", "database")
    pod_volumes = database["spec"]["template"]["spec"]["volumes"]
    data_volume = next(volume for volume in pod_volumes if volume["name"] == "database-data")
    assert data_volume == {"name": "database-data", "emptyDir": {}}
    assert validate_compose_artifact(ephemeral_catalog, overlay, compose_yaml) == []
    assert validate_helm_artifact(ephemeral_catalog, overlay, chart) == []
    assert semantic_parity(ephemeral_catalog, overlay, compose_yaml, chart) == []


def test_catalog_volume_access_mode_is_rendered_without_a_helm_only_override(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    volumes = catalog.volumes.copy()
    volumes["database-data"] = volumes["database-data"].model_copy(
        update={"access_mode": "ReadWriteMany"}
    )
    shared_catalog = catalog.model_copy(update={"volumes": volumes})
    chart = render_helm(shared_catalog, production_overlay)
    pvc = named(documents(chart, "PersistentVolumeClaim"), "d0.dev/volume", "database-data")
    assert pvc["spec"]["accessModes"] == ["ReadWriteMany"]
    assert validate_helm_artifact(shared_catalog, production_overlay, chart) == []


def test_compose_models_health_initialization_exposure_and_external_secrets(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    document = yaml.safe_load(render_compose(catalog, production_overlay))
    api = document["services"]["api"]
    assert api["depends_on"]["database"] == {"condition": "service_healthy"}
    assert api["depends_on"]["initialize-database"] == {
        "condition": "service_completed_successfully"
    }
    assert api["healthcheck"]["test"] == ["CMD", "/bin/api-health", "--ready"]
    assert api["secrets"] == [
        {
            "source": "api-database",
            "target": "/run/secrets/api-database/credentials",
            "uid": "1000",
            "gid": "1000",
            "mode": 0o440,
        }
    ]
    assert "ports" not in api
    assert document["services"]["edge"]["ports"][0]["host_ip"] == "::"
    assert "ports" not in document["services"]["console"]
    assert document["volumes"]["database-data"]["name"] == "d0-production-test_database-data"
    assert document["volumes"]["database-data"]["labels"]["d0.dev/owner"] == "database"
    assert all(secret["external"] for secret in document["secrets"].values())
    backup = document["services"]["backup"]
    assert backup["profiles"] == ["operations"]
    assert backup["environment"]["D0_RETENTION_GENERATIONS"] == "30"
    assert backup["environment"]["D0_RETENTION_DAYS"] == "30"


def test_helm_models_state_initialization_rollout_network_and_scheduling(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    chart = render_helm(catalog, production_overlay)
    scheduler = named(documents(chart, "Deployment"), "d0.dev/service", "scheduler")
    assert scheduler["spec"]["strategy"] == {"type": "Recreate"}
    assert scheduler["spec"]["replicas"] == 1
    database = named(documents(chart, "StatefulSet"), "d0.dev/service", "database")
    assert database["spec"]["serviceName"] == "d0prod-database"
    pvc = named(documents(chart, "PersistentVolumeClaim"), "d0.dev/volume", "database-data")
    assert pvc["metadata"]["annotations"]["helm.sh/resource-policy"] == "keep"
    assert pvc["metadata"]["labels"]["d0.dev/owner"] == "database"
    assert pvc["spec"]["resources"]["requests"]["storage"] == "10Gi"
    initialization = named(documents(chart, "Job"), "d0.dev/job", "initialize-database")
    assert initialization["spec"]["backoffLimit"] == 2
    assert initialization["spec"]["activeDeadlineSeconds"] == 900
    api = named(documents(chart, "Deployment"), "d0.dev/service", "api")
    waits = api["spec"]["template"]["spec"]["initContainers"]
    wait_job = next(container for container in waits if container["name"].startswith("wait-job-"))
    assert f"job/{initialization['metadata']['name']}" in wait_job["command"]
    assert not any(
        service["metadata"]["labels"].get("d0.dev/service") == "scheduler"
        for service in documents(chart, "Service")
    )
    cron = named(documents(chart, "CronJob"), "d0.dev/operational-job", "backup")
    assert cron["spec"]["schedule"] == "0 2 * * *"
    assert cron["spec"]["timeZone"] == "UTC"
    assert cron["spec"]["concurrencyPolicy"] == "Forbid"
    assert cron["spec"]["startingDeadlineSeconds"] == 3600
    assert cron["spec"]["jobTemplate"]["spec"]["activeDeadlineSeconds"] == 3300
    policies = documents(chart, "NetworkPolicy")
    assert len(policies) == 7
    api_policy = named(policies, "d0.dev/service", "api")
    assert {"podSelector": {"matchLabels": {"d0.dev/service": "edge"}}} in api_policy["spec"][
        "ingress"
    ][0]["from"]
    assert len(documents(chart, "Ingress")) == 1
    assert all(document.get("kind") != "Secret" for document in chart.documents())


def test_rollout_revision_changes_job_identity_and_workload_digests(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    first = render_helm(catalog, production_overlay)
    changed = production_overlay.model_copy(update={"rollout_revision": "production-2"})
    second = render_helm(catalog, changed)
    first_job = named(documents(first, "Job"), "d0.dev/job", "initialize-database")
    second_job = named(documents(second, "Job"), "d0.dev/job", "initialize-database")
    assert first_job["metadata"]["name"] != second_job["metadata"]["name"]
    first_api = named(documents(first, "Deployment"), "d0.dev/service", "api")
    second_api = named(documents(second, "Deployment"), "d0.dev/service", "api")
    first_annotations = first_api["spec"]["template"]["metadata"]["annotations"]
    second_annotations = second_api["spec"]["template"]["metadata"]["annotations"]
    assert first_annotations["d0.dev/config-digest"] != second_annotations["d0.dev/config-digest"]
    assert first_annotations["d0.dev/secret-digest"] != second_annotations["d0.dev/secret-digest"]
    assert (
        first_annotations["d0.dev/pod-config-digest"]
        != second_annotations["d0.dev/pod-config-digest"]
    )


def test_external_secret_reference_rollout_is_reflected_in_both_targets(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    secrets = production_overlay.secrets.copy()
    secrets["api-database"] = SecretReference(name="prod-api-database-next", key="credentials")
    changed = production_overlay.model_copy(update={"secrets": secrets})
    compose = yaml.safe_load(render_compose(catalog, changed))
    assert compose["secrets"]["api-database"]["name"] == "prod-api-database-next"
    chart = render_helm(catalog, changed)
    api = named(documents(chart, "Deployment"), "d0.dev/service", "api")
    environment = api["spec"]["template"]["spec"]["containers"][0]["env"]
    secret_env = next(item for item in environment if item["name"] == "D0_SECRET_API_DATABASE")
    assert secret_env["valueFrom"]["secretKeyRef"] == {
        "name": "prod-api-database-next",
        "key": "credentials",
    }


def test_commands_execution_security_and_job_mounts_pass_both_artifact_audits(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    services = catalog.services.copy()
    api = services["api"]
    health = api.health.model_copy(
        update={
            "readiness": api.health.readiness.model_copy(
                update={"test": ("CMD-SHELL", 'test -n "$D0_SECRET_API_DATABASE_FILE"')}
            )
        }
    )
    services["api"] = api.model_copy(
        update={
            "command": ("sh", "-c", 'printf "%s" "$D0_SECRET_API_DATABASE_FILE"'),
            "health": health,
            "user_id": 2000,
            "group_id": 2001,
            "read_only_root": False,
        }
    )
    jobs = catalog.jobs.copy()
    jobs["initialize-database"] = jobs["initialize-database"].model_copy(
        update={
            "command": ("/operations/init.sh",),
            "volume_mounts": (VolumeMount(name="database-data", path="/backup"),),
        }
    )
    extended = catalog.model_copy(update={"services": services, "jobs": jobs})

    compose_yaml = render_compose(extended, production_overlay)
    compose = yaml.safe_load(compose_yaml)
    assert compose["services"]["api"]["command"] == [
        "sh",
        "-c",
        'printf "%s" "$$D0_SECRET_API_DATABASE_FILE"',
    ]
    assert compose["services"]["api"]["healthcheck"]["test"] == [
        "CMD-SHELL",
        'test -n "$$D0_SECRET_API_DATABASE_FILE"',
    ]
    assert compose["services"]["api"]["user"] == "2000:2001"
    assert compose["services"]["api"]["read_only"] is False
    assert compose["services"]["api"]["secrets"] == [
        {
            "source": "api-database",
            "target": "/run/secrets/api-database/credentials",
            "uid": "2000",
            "gid": "2001",
            "mode": 0o440,
        }
    ]
    assert compose["services"]["edge"]["secrets"] == [
        {
            "source": "_d0_tls_certificate",
            "target": "/run/d0-tls/tls.crt",
            "uid": "1000",
            "gid": "1000",
            "mode": 0o400,
        },
        {
            "source": "_d0_tls_private_key",
            "target": "/run/d0-tls/tls.key",
            "uid": "1000",
            "gid": "1000",
            "mode": 0o400,
        },
    ]
    assert compose["services"]["api"]["environment"]["D0_SERVICE_API_HOST"] == "api"
    assert compose["services"]["api"]["environment"]["D0_SERVICE_DATABASE_HOST"] == "database"
    assert compose["services"]["initialize-database"]["command"] == ["/operations/init.sh"]
    assert compose["services"]["initialize-database"]["volumes"] == [
        {
            "type": "volume",
            "source": "database-data",
            "target": "/backup",
            "read_only": False,
        }
    ]
    chart = render_helm(extended, production_overlay)
    api = named(documents(chart, "Deployment"), "d0.dev/service", "api")
    api_container = api["spec"]["template"]["spec"]["containers"][0]
    assert api_container["command"] == ["sh", "-c", 'printf "%s" "$D0_SECRET_API_DATABASE_FILE"']
    assert api_container["readinessProbe"]["exec"]["command"] == [
        "/bin/sh",
        "-c",
        'test -n "$D0_SECRET_API_DATABASE_FILE"',
    ]
    assert api["spec"]["template"]["spec"]["securityContext"]["fsGroup"] == 2001
    assert api_container["securityContext"]["runAsUser"] == 2000
    assert api_container["securityContext"]["runAsGroup"] == 2001
    assert api_container["securityContext"]["readOnlyRootFilesystem"] is False
    assert {
        "name": "D0_SERVICE_API_HOST",
        "value": "d0prod-api",
    } in api_container["env"]
    assert {
        "name": "D0_SERVICE_DATABASE_HOST",
        "value": "d0prod-database",
    } in api_container["env"]
    initialization = named(documents(chart, "Job"), "d0.dev/job", "initialize-database")
    job_container = initialization["spec"]["template"]["spec"]["containers"][0]
    assert job_container["command"] == ["/operations/init.sh"]
    assert {"name": "database-data", "mountPath": "/backup", "readOnly": False} in job_container[
        "volumeMounts"
    ]
    edge = named(documents(chart, "Deployment"), "d0.dev/service", "edge")
    edge_pod = edge["spec"]["template"]["spec"]
    edge_container = edge_pod["containers"][0]
    assert {
        "name": "D0_TLS_CERTIFICATE_FILE",
        "value": "/run/d0-tls/tls.crt",
    } in edge_container["env"]
    assert {
        "name": "D0_TLS_PRIVATE_KEY_FILE",
        "value": "/run/d0-tls/tls.key",
    } in edge_container["env"]
    assert {
        "name": "d0-tls-certificate",
        "mountPath": "/run/d0-tls/tls.crt",
        "subPath": "tls.crt",
        "readOnly": True,
    } in edge_container["volumeMounts"]
    assert {
        "name": "d0-tls-private-key",
        "mountPath": "/run/d0-tls/tls.key",
        "subPath": "tls.key",
        "readOnly": True,
    } in edge_container["volumeMounts"]
    assert {
        "name": "d0-tls-certificate",
        "secret": {
            "secretName": "prod-edge-tls",
            "items": [{"key": "tls.crt", "path": "tls.crt"}],
            "defaultMode": 0o440,
        },
    } in edge_pod["volumes"]
    assert {
        "name": "d0-tls-private-key",
        "secret": {
            "secretName": "prod-edge-tls",
            "items": [{"key": "tls.key", "path": "tls.key"}],
            "defaultMode": 0o440,
        },
    } in edge_pod["volumes"]
    assert validate_compose_artifact(extended, production_overlay, compose_yaml) == []
    assert validate_helm_artifact(extended, production_overlay, chart) == []
    assert semantic_parity(extended, production_overlay, compose_yaml, chart) == []


def test_local_file_secrets_render_only_in_compose_and_keep_kubernetes_external(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    secrets = local_overlay.secrets.copy()
    secrets["api-database"] = secrets["api-database"].model_copy(
        update={"file": ".runtime/secrets/api-database"}
    )
    overlay = local_overlay.model_copy(update={"secrets": secrets})

    compose_yaml = render_compose(catalog, overlay)
    compose = yaml.safe_load(compose_yaml)
    assert compose["secrets"]["api-database"] == {
        "name": "local-api-database",
        "file": ".runtime/secrets/api-database",
    }
    assert compose["services"]["api"]["secrets"] == [
        {
            "source": "api-database",
            "target": "/run/secrets/api-database/credentials",
            "uid": "1000",
            "gid": "1000",
            "mode": 0o440,
        }
    ]
    chart = render_helm(catalog, overlay)
    api = named(documents(chart, "Deployment"), "d0.dev/service", "api")
    pod = api["spec"]["template"]["spec"]
    environment = pod["containers"][0]["env"]
    assert {
        "name": "D0_SECRET_API_DATABASE_FILE",
        "value": "/run/secrets/api-database/credentials",
    } in environment
    assert {
        "name": "secret-api-database",
        "mountPath": "/run/secrets/api-database",
        "readOnly": True,
    } in pod["containers"][0]["volumeMounts"]
    assert {
        "name": "secret-api-database",
        "secret": {
            "secretName": "local-api-database",
            "items": [{"key": "credentials", "path": "credentials"}],
            "defaultMode": 0o440,
        },
    } in pod["volumes"]
    assert validate_compose_artifact(catalog, overlay, compose_yaml) == []
    assert validate_helm_artifact(catalog, overlay, chart) == []
    assert semantic_parity(catalog, overlay, compose_yaml, chart) == []


def test_unselected_modules_and_their_configuration_are_completely_pruned(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    images = {
        name: image
        for name, image in production_overlay.images.items()
        if name not in {"scheduler", "console"}
    }
    resources = {
        name: value
        for name, value in production_overlay.resources.items()
        if name not in {"scheduler", "console"}
    }
    replicas = {
        name: value
        for name, value in production_overlay.replicas.items()
        if name not in {"scheduler", "console"}
    }
    config = {
        name: value
        for name, value in production_overlay.config.items()
        if name != "CONSOLE_READ_ONLY"
    }
    exposures = {"edge": production_overlay.exposures["edge"]}
    overlay = production_overlay.model_copy(
        update={
            "modules": frozenset(),
            "images": images,
            "resources": resources,
            "replicas": replicas,
            "config": config,
            "exposures": exposures,
        }
    )
    compose = yaml.safe_load(render_compose(catalog, overlay))
    chart = render_helm(catalog, overlay)
    assert "scheduler" not in compose["services"]
    assert "console" not in compose["services"]
    assert not any(
        document.get("metadata", {}).get("labels", {}).get("d0.dev/module")
        in {"scheduling", "management"}
        for document in chart.documents()
    )
    assert semantic_parity(catalog, overlay, render_compose(catalog, overlay), chart) == []


def test_actual_compose_tampering_fails_dependency_and_resource_audits(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    document = yaml.safe_load(render_compose(catalog, production_overlay))
    document["services"]["api"]["depends_on"]["initialize-database"]["condition"] = (
        "service_started"
    )
    document["services"]["api"]["deploy"]["resources"]["limits"]["cpus"] = "0.5"
    tampered = yaml.safe_dump(document, sort_keys=False)
    errors = validate_compose_artifact(catalog, production_overlay, tampered)
    assert "Compose api: dependency conditions differ" in errors
    assert "Compose api: resource requests/limits differ" in errors


def test_actual_helm_tampering_fails_network_and_secret_key_audits(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    chart = render_helm(catalog, production_overlay)
    artifacts = [
        document for document in chart.documents() if document.get("kind") != "NetworkPolicy"
    ]
    api = named(documents(chart, "Deployment"), "d0.dev/service", "api")
    # Reinsert one modified API Deployment, avoiding duplicate resource identities.
    artifacts = [
        document
        for document in artifacts
        if not (
            document.get("kind") == "Deployment"
            and document.get("metadata", {}).get("labels", {}).get("d0.dev/service") == "api"
        )
    ]
    modified_api = yaml.safe_load(yaml.safe_dump(api))
    environment = modified_api["spec"]["template"]["spec"]["containers"][0]["env"]
    secret_env = next(item for item in environment if item["name"] == "D0_SECRET_API_DATABASE")
    secret_env["valueFrom"]["secretKeyRef"]["key"] = "wrong-key"
    artifacts.append(modified_api)
    tampered = yaml.safe_dump_all(artifacts, sort_keys=False)
    errors = validate_helm_artifact(catalog, production_overlay, tampered)
    assert "Helm NetworkPolicies do not cover exactly the active services" in errors
    assert "Helm api: configuration/external secret semantics differ" in errors
    assert semantic_parity(
        catalog, production_overlay, render_compose(catalog, production_overlay), tampered
    )


def test_local_artifacts_allow_http_and_loopback_management_without_management_ingress(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    compose = yaml.safe_load(render_compose(catalog, local_overlay))
    assert compose["services"]["console"]["ports"][0]["host_ip"] == "127.0.0.1"
    chart = render_helm(catalog, local_overlay)
    ingress = documents(chart, "Ingress")
    assert len(ingress) == 1
    assert ingress[0]["metadata"]["labels"]["d0.dev/service"] == "edge"
    assert "tls" not in ingress[0]["spec"]
    assert validate_helm_artifact(catalog, local_overlay, chart) == []
    assert (
        semantic_parity(catalog, local_overlay, render_compose(catalog, local_overlay), chart) == []
    )


def test_ip_origins_render_hostless_ingress_rules_without_losing_dns_rules(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    overlay = local_overlay.model_copy(
        update={
            "public_origins": (
                "http://127.0.0.1:8080",
                "http://[::1]:8080",
                "http://localhost:8080",
            )
        }
    )
    chart = render_helm(catalog, overlay)
    ingress = documents(chart, "Ingress")[0]
    assert ["host" in rule for rule in ingress["spec"]["rules"]] == [False, False, True]
    assert ingress["spec"]["rules"][2]["host"] == "localhost"
    assert validate_helm_artifact(catalog, overlay, chart) == []
    assert semantic_parity(catalog, overlay, render_compose(catalog, overlay), chart) == []


def test_docker_compose_executable_accepts_the_actual_file(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Docker with the Compose plugin is required for the real Compose parser test")
    compose_yaml = render_compose(catalog, production_overlay)
    completed = subprocess.run(  # noqa: S603 - resolved Docker executable and fixed argv
        [docker, "compose", "--file", "-", "config", "--quiet"],
        check=False,
        capture_output=True,
        text=True,
        input=compose_yaml,
    )
    assert completed.returncode == 0, completed.stderr


def test_helm_executable_accepts_the_actual_chart(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay, tmp_path: Path
) -> None:
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("Helm executable is required for the real chart parser test")
    directory = tmp_path / "chart"
    chart = render_helm(catalog, production_overlay)
    chart.write(directory)
    completed = subprocess.run(  # noqa: S603 - resolved Helm executable and fixed argv
        [
            helm,
            "template",
            production_overlay.release,
            str(directory),
            "--namespace",
            production_overlay.namespace,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    parsed = [document for document in yaml.safe_load_all(completed.stdout) if document]
    assert len(parsed) == len(chart.documents())
