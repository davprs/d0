# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for deployment security and lifecycle hardening."""

from __future__ import annotations

import copy
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from d0.deployment import (
    DeploymentCatalog,
    ProductionOverlay,
    check_production,
    render_compose,
    render_helm,
    semantic_parity,
    validate_compose_artifact,
    validate_helm_artifact,
)
from d0.deployment.operations import (
    _cron_to_systemd,
    render_host_systemd_timer,
    setup_rendered,
)


def _document(documents: list[dict[str, Any]], kind: str, label: str, name: str) -> dict[str, Any]:
    return next(
        document
        for document in documents
        if document.get("kind") == kind
        and document.get("metadata", {}).get("labels", {}).get(label) == name
    )


def _helm_yaml(documents: list[dict[str, Any]]) -> str:
    return yaml.safe_dump_all(documents, sort_keys=False)


def test_missing_active_references_are_validation_failures_not_key_errors(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    secrets = production_overlay.secrets.copy()
    secrets.pop("api-database")
    config = production_overlay.config.copy()
    config.pop("API_MODE")
    changed = production_overlay.model_copy(update={"secrets": secrets, "config": config})

    report = check_production(catalog, changed)

    assert report.failed
    assert "missing secret references for api-database" in report.results[0].detail
    assert "missing configuration for API_MODE" in report.results[0].detail
    assert all("KeyError" not in result.detail for result in report.results)


def test_compose_tls_allowlist_and_secret_keys_have_explicit_mount_semantics(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose = yaml.safe_load(render_compose(catalog, production_overlay))
    edge = compose["services"]["edge"]
    environment = edge["environment"]

    assert yaml.safe_load(environment["D0_EXPOSURE_ALLOWLIST"]) == [
        "192.0.2.10/32",
        "2001:db8::10/128",
    ]
    assert environment["D0_TLS_VERIFY"] == "true"
    assert environment["D0_HSTS"] == "max-age=31536000"
    unverified = production_overlay.model_copy(
        update={"tls": production_overlay.tls.model_copy(update={"verify": False})}
    )
    unverified_environment = yaml.safe_load(render_compose(catalog, unverified))["services"][
        "edge"
    ]["environment"]
    assert unverified_environment["D0_HSTS"] == ""
    assert environment["D0_TLS_CERTIFICATE_FILE"] == "/run/d0-tls/tls.crt"
    assert environment["D0_TLS_PRIVATE_KEY_FILE"] == "/run/d0-tls/tls.key"
    assert environment["D0_ORIGIN_HOST_MAP"] == (
        '"service.example.test" "https://service.example.test";'
    )
    assert environment["D0_REAL_IP_DIRECTIVES"].splitlines() == [
        "set_real_ip_from 10.0.0.0/8;",
        "set_real_ip_from 2001:db8:1::/48;",
        "real_ip_header X-Forwarded-For;",
        "real_ip_recursive on;",
    ]
    assert edge["secrets"][-2:] == [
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
    assert compose["secrets"]["_d0_tls_certificate"]["name"] == "prod-edge-tls"
    assert compose["secrets"]["_d0_tls_private_key"]["name"] == "prod-edge-tls-tls-key"
    assert compose["services"]["api"]["secrets"][0]["target"].endswith("/credentials")


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (("services", "api", "privileged"), True, "least-privilege security context"),
        (("services", "api", "cap_add"), ["NET_ADMIN"], "least-privilege security context"),
        (
            ("services", "backup", "volumes"),
            ["/host/source:/tmp"],
            "bind/source mount is forbidden",
        ),
        (
            ("services", "edge", "ports", 0, "published"),
            8443,
            "exposure host/port/target differs",
        ),
        (
            ("services", "edge", "environment", "D0_EXPOSURE_ALLOWLIST"),
            '["0.0.0.0/0"]',
            "configuration/health/secret environment differs",
        ),
        (
            ("services", "api", "secrets", 0, "target"),
            "/run/secrets/api-database/wrong-key",
            "key-specific external secret mounts differ",
        ),
        (("services", "backup", "image"), "example/backup:latest", "image differs"),
        (
            ("services", "api", "environment", "D0_LIVENESS_PROBE_COMMAND"),
            '["/bin/false"]',
            "configuration/health/secret environment differs",
        ),
    ],
)
def test_compose_actual_artifact_rejects_security_and_forbidden_drift(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    path: tuple[str, ...],
    value: Any,
    expected: str,
) -> None:
    document = yaml.safe_load(render_compose(catalog, production_overlay))
    target = document
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    errors = validate_compose_artifact(
        catalog, production_overlay, yaml.safe_dump(document, sort_keys=False)
    )

    assert any(expected in error for error in errors)


def test_helm_network_policy_and_ingress_rules_are_audited_not_just_counted(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    documents = render_helm(catalog, production_overlay).documents()
    policy = _document(documents, "NetworkPolicy", "d0.dev/service", "edge")
    policy["spec"]["ingress"] = []
    ingress = _document(documents, "Ingress", "d0.dev/service", "edge")
    ingress["spec"]["rules"][0]["host"] = "attacker.example.test"
    ingress["spec"]["tls"][0]["secretName"] = "attacker-tls"
    ingress["metadata"]["annotations"]["nginx.ingress.kubernetes.io/whitelist-source-range"] = (
        "0.0.0.0/0"
    )

    errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))

    assert "Helm edge: NetworkPolicy rules/CIDR policy differ" in errors
    assert "Helm edge: Ingress hosts/backend/TLS differ" in errors
    assert "Helm edge: Ingress source allowlist differs" in errors
    assert semantic_parity(
        catalog,
        production_overlay,
        render_compose(catalog, production_overlay),
        _helm_yaml(documents),
    )


def test_helm_every_main_and_init_container_is_audited(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    documents = render_helm(catalog, production_overlay).documents()
    api = _document(documents, "Deployment", "d0.dev/service", "api")
    pod = api["spec"]["template"]["spec"]
    pod["containers"].append(copy.deepcopy(pod["containers"][0]))
    pod["containers"][1]["name"] = "unaudited-sidecar"
    pod["initContainers"][0]["image"] = "bitnami/kubectl:latest"
    pod["initContainers"][0]["securityContext"]["runAsUser"] = 0
    pod["initContainers"][0]["command"].remove("--namespace")
    backup = _document(documents, "CronJob", "d0.dev/operational-job", "backup")
    backup_container = backup["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    backup_container["image"] = "example/backup:latest"
    backup_container["securityContext"]["runAsUser"] = 0

    errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))

    assert "Helm api: expected exactly one main container" in errors
    assert "Helm api: dependency waiter image differs" in errors
    assert "Helm api: dependency waiter security context differs" in errors
    assert "Helm api: namespaced dependency wait command differs" in errors
    assert "Helm backup: image differs" in errors
    assert "Helm backup: least-privilege security context differs" in errors


def test_all_dependency_waits_have_an_explicit_workload_namespace(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    documents = render_helm(catalog, production_overlay).documents()
    waiters = [
        container
        for document in documents
        if document.get("kind") in {"Deployment", "StatefulSet", "Job", "CronJob"}
        for pod_spec in [
            (
                document["spec"]["jobTemplate"]["spec"]["template"]["spec"]
                if document.get("kind") == "CronJob"
                else document["spec"]["template"]["spec"]
            )
        ]
        for container in pod_spec.get("initContainers", [])
    ]

    assert waiters
    for waiter in waiters:
        command = waiter["command"]
        index = command.index("--namespace")
        assert command[index + 1] == production_overlay.namespace


def test_compose_and_helm_health_cover_startup_readiness_and_liveness(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose_yaml = render_compose(catalog, production_overlay)
    compose = yaml.safe_load(compose_yaml)
    environment = compose["services"]["api"]["environment"]
    assert yaml.safe_load(environment["D0_STARTUP_PROBE_COMMAND"]) == [
        "/bin/api-health",
        "--startup",
    ]
    assert yaml.safe_load(environment["D0_READINESS_PROBE_COMMAND"]) == [
        "/bin/api-health",
        "--ready",
    ]
    assert yaml.safe_load(environment["D0_LIVENESS_PROBE_COMMAND"]) == [
        "/bin/api-health",
        "--live",
    ]
    assert compose["services"]["api"]["healthcheck"]["start_period"] == "30s"
    chart = render_helm(catalog, production_overlay)
    api = _document(chart.documents(), "Deployment", "d0.dev/service", "api")
    container = api["spec"]["template"]["spec"]["containers"][0]
    assert container["startupProbe"]["exec"]["command"][-1] == "--startup"
    assert container["readinessProbe"]["exec"]["command"][-1] == "--ready"
    assert container["livenessProbe"]["exec"]["command"][-1] == "--live"
    assert semantic_parity(catalog, production_overlay, compose_yaml, chart) == []


def test_setup_prunes_only_marked_generated_scheduler_files(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay, tmp_path: Path
) -> None:
    output = tmp_path / "rendered"
    setup_rendered(catalog, production_overlay, output)
    user_service = output / "operations-retired.service"
    user_timer = output / "operations-user.timer"
    user_service.write_text("# User-owned service; do not remove\n", encoding="utf-8")
    user_timer.write_text(
        "# User-owned timer with a license-looking header; no ownership marker\n",
        encoding="utf-8",
    )

    pruned_catalog = catalog.model_copy(update={"operational_jobs": {}})
    images = production_overlay.images.copy()
    images.pop("backup")
    resources = production_overlay.resources.copy()
    resources.pop("backup")
    schedules = production_overlay.schedules.copy()
    schedules.pop("backup")
    secrets = production_overlay.secrets.copy()
    secrets.pop("backup-repository")
    pruned_overlay = production_overlay.model_copy(
        update={
            "images": images,
            "resources": resources,
            "schedules": schedules,
            "secrets": secrets,
        }
    )
    setup_rendered(pruned_catalog, pruned_overlay, output)

    assert not (output / "operations-backup.service").exists()
    assert not (output / "operations-backup.timer").exists()
    assert user_service.read_text(encoding="utf-8") == "# User-owned service; do not remove\n"
    assert "User-owned timer" in user_timer.read_text(encoding="utf-8")

    setup_rendered(pruned_catalog, pruned_overlay, output, host_scheduler=False)
    assert not (output / "operations.cron").exists()
    assert user_service.exists()
    assert user_timer.exists()


@pytest.mark.parametrize(
    ("cron", "expected"),
    [
        (
            "*/15 0-23/2 * 1-12/2 1,3,5",
            "Mon,Wed,Fri *-01..12/2-* 00..23/2:00/15:00",
        ),
        ("5,10,20 1,2,3 * * 6-7", "Sat..Sun *-*-* 01,02,03:05,10,20:00"),
        (
            "0 0 1,15 * 0",
            "*-*-01,15 00:00:00\nOnCalendar=Sun *-*-* 00:00:00",
        ),
        ("0 0 * * */2", "Sun,Tue,Thu,Sat *-*-* 00:00:00"),
    ],
)
def test_cron_ranges_steps_and_lists_convert_to_valid_systemd_calendars(
    cron: str, expected: str
) -> None:
    converted = _cron_to_systemd(cron)
    assert converted == expected
    systemd_analyze = shutil.which("systemd-analyze")
    if systemd_analyze is None:
        pytest.skip("systemd-analyze is required for calendar parser verification")
    for expression in converted.split("\nOnCalendar="):
        completed = subprocess.run(  # noqa: S603 - resolved analyzer and fixed argv
            [systemd_analyze, "calendar", f"{expression} UTC"],
            check=False,
            capture_output=True,
            text=True,
        )
        assert completed.returncode == 0, completed.stderr


def test_systemd_timer_applies_utc_to_every_cron_or_calendar(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    schedules = production_overlay.schedules.copy()
    schedules["backup"] = schedules["backup"].model_copy(update={"cron": "0 0 1,15 * 0"})
    overlay = production_overlay.model_copy(update={"schedules": schedules})

    timer = render_host_systemd_timer(catalog, overlay, job_name="backup")

    assert "OnCalendar=*-*-01,15 00:00:00 UTC\n" in timer
    assert "OnCalendar=Sun *-*-* 00:00:00 UTC\n" in timer


def test_initialization_job_identity_covers_all_immutable_pod_inputs(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    def job_name(overlay: ProductionOverlay, source: DeploymentCatalog = catalog) -> str:
        chart = render_helm(source, overlay)
        job = _document(chart.documents(), "Job", "d0.dev/job", "initialize-database")
        return job["metadata"]["name"]

    original = job_name(production_overlay)
    images = production_overlay.images.copy()
    images["initialize-database"] = images["initialize-database"].replace("f" * 64, "a" * 64)
    resources = production_overlay.resources.copy()
    initialization_resources = resources["initialize-database"]
    resources["initialize-database"] = initialization_resources.model_copy(
        update={"limits": initialization_resources.limits.model_copy(update={"cpu": "1500m"})}
    )
    changed_catalog = catalog.model_copy(
        update={
            "jobs": {
                **catalog.jobs,
                "initialize-database": catalog.jobs["initialize-database"].model_copy(
                    update={"backoff_seconds": 6}
                ),
            }
        }
    )
    changed = [
        production_overlay.model_copy(update={"images": images}),
        production_overlay.model_copy(update={"resources": resources}),
        production_overlay.model_copy(
            update={"utility_image": "bitnami/kubectl@sha256:" + "3" * 64}
        ),
    ]

    assert all(job_name(overlay) != original for overlay in changed)
    assert job_name(production_overlay, changed_catalog) != original
