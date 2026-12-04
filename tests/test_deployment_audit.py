# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Offline/live production evidence and secret-safe report tests."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from d0.deployment import (
    CheckStatus,
    CommandResult,
    DeploymentCatalog,
    LocalOverlay,
    ProductionOverlay,
    check_production,
)
from d0.deployment.audit import _normalize_live_pod_spec, check_production_paths


class Runner:
    def __init__(
        self,
        returncode: int = 0,
        *,
        release: str = "d0prod",
        namespace: str = "d0-production-test",
        items: list[dict[str, Any]] | None = None,
        malformed: str | None = None,
        release_status: str = "deployed",
    ) -> None:
        self.returncode = returncode
        self.release = release
        self.namespace = namespace
        self.items = [] if items is None else items
        self.malformed = malformed
        self.release_status = release_status
        self.commands: list[list[str]] = []

    def run(self, command: list[str]) -> CommandResult:
        self.commands.append(command)
        if self.returncode != 0:
            return CommandResult(self.returncode)
        if self.malformed is not None and command[0] == self.malformed:
            return CommandResult(0, "not-json")
        if command[0] == "helm":
            payload = {
                "name": self.release,
                "namespace": self.namespace,
                "info": {"status": self.release_status},
            }
        else:
            payload = {"apiVersion": "v1", "kind": "List", "items": self.items}
        return CommandResult(0, json.dumps(payload))


def test_offline_report_distinguishes_not_run_live_evidence(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    report = check_production(catalog, production_overlay)
    assert report.status is CheckStatus.NOT_RUN
    assert not report.failed
    assert [result.status for result in report.results] == [
        CheckStatus.PASS,
        CheckStatus.PASS,
        CheckStatus.PASS,
        CheckStatus.PASS,
        CheckStatus.NOT_RUN,
    ]
    assert report.results[-1].name == "live-cluster"
    assert "PASS source-overlay" in report.as_text()
    assert "NOT_RUN overall" in report.as_text()


def test_local_overlay_fails_closed_instead_of_becoming_a_production_waiver(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    report = check_production(catalog, local_overlay)
    assert report.failed
    assert report.results[0].status is CheckStatus.FAIL
    assert "local overlay" in report.results[0].detail


def test_live_evidence_uses_only_nonmutating_commands(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    runner = Runner(items=healthy_live_items)
    report = check_production(catalog, production_overlay, live=True, runner=runner)
    assert report.status is CheckStatus.PASS
    assert len(runner.commands) == 2
    assert runner.commands[0][:3] == ["helm", "status", production_overlay.release]
    assert runner.commands[1][:3] == [
        "kubectl",
        "get",
        "deployments,statefulsets,jobs,cronjobs,pods",
    ]
    assert all("--namespace" in command for command in runner.commands)
    assert not any(
        action in command
        for command in runner.commands
        for action in ("apply", "delete", "edit", "patch", "scale", "rollout")
    )


def test_live_failure_is_fail_not_a_warning_or_permanent_waiver(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    report = check_production(catalog, production_overlay, live=True, runner=Runner(1))
    assert report.failed
    assert report.results[-1].status is CheckStatus.FAIL
    assert "non-mutating command failed" in report.results[-1].detail


@pytest.mark.parametrize(
    ("runner_arguments", "expected"),
    [
        ({"release": "obsolete-release"}, "Helm release name differs"),
        ({"namespace": "wrong-namespace"}, "Helm release namespace differs"),
        ({"release_status": "failed"}, "Helm release is not deployed"),
        ({"malformed": "helm"}, "invalid structured live output: helm"),
        ({"malformed": "kubectl"}, "invalid structured live output: kubectl"),
    ],
)
def test_live_release_identity_and_structured_output_fail_closed(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
    runner_arguments: dict[str, Any],
    expected: str,
) -> None:
    report = check_production(
        catalog,
        production_overlay,
        live=True,
        runner=Runner(items=healthy_live_items, **runner_arguments),
    )
    assert report.failed
    assert expected in report.results[-1].detail


def test_live_workload_readiness_images_inventory_and_pod_health_are_verified(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    api = next(
        item
        for item in items
        if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
    )
    api["status"]["readyReplicas"] = 0
    api_pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
    )
    api_pod["spec"]["containers"][0]["image"] = "example/api@sha256:" + "9" * 64
    api_pod["status"]["containerStatuses"][0]["ready"] = False
    initialization = next(item for item in items if item["kind"] == "Job")
    initialization["status"] = {"succeeded": 0, "active": 0, "failed": 3}
    obsolete = copy.deepcopy(api)
    obsolete["metadata"]["name"] = "d0prod-obsolete"
    items.append(obsolete)

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    detail = report.results[-1].detail
    assert report.failed
    assert "readyReplicas is not 2" in detail
    assert "containers identities/images differ" in detail
    assert "a main container is not ready/running" in detail
    assert "initialization Job has no successful completion" in detail
    assert "unexpected or obsolete workload: Deployment d0prod-obsolete" in detail


def test_live_missing_workload_and_failed_current_pod_fail(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    items = [
        item
        for item in items
        if not (item["kind"] == "CronJob" and item["metadata"]["name"] == "d0prod-backup")
    ]
    database_pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "database"
    )
    database_pod["status"]["phase"] = "Failed"

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert "live missing workload: CronJob d0prod-backup" in report.results[-1].detail
    assert "unhealthy phase" in report.results[-1].detail


def _append_failed_attempt_pod(items: list[dict[str, Any]], label: str, semantic_name: str) -> None:
    successful = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get(label) == semantic_name
    )
    failed = copy.deepcopy(successful)
    failed["metadata"]["name"] = f"{successful['metadata']['name']}-failed-attempt"
    failed["status"]["phase"] = "Failed"
    for container in failed["status"]["containerStatuses"]:
        container["state"] = {"terminated": {"exitCode": 1}}
    items.append(failed)


def _append_runtime_job(
    items: list[dict[str, Any]], namespace: str, status: dict[str, int]
) -> None:
    cron = next(item for item in items if item["kind"] == "CronJob")
    runtime_name = "d0prod-backup-29473200"
    items.append(
        {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": runtime_name,
                "namespace": namespace,
                "ownerReferences": [{"kind": "CronJob", "name": "d0prod-backup"}],
            },
            "spec": cron["spec"]["jobTemplate"]["spec"],
            "status": status,
        }
    )
    template = copy.deepcopy(cron["spec"]["jobTemplate"]["spec"]["template"])
    spec = template["spec"]
    items.append(
        {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {
                **template["metadata"],
                "name": f"{runtime_name}-pod",
                "namespace": namespace,
                "ownerReferences": [{"kind": "Job", "name": runtime_name}],
            },
            "spec": spec,
            "status": {
                "phase": "Succeeded",
                "initContainerStatuses": [
                    {"name": container["name"], "state": {"terminated": {"exitCode": 0}}}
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
    )


def test_live_cronjob_owned_successful_retried_runtime_job_and_pod_are_accepted(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    _append_runtime_job(
        items, production_overlay.namespace, {"succeeded": 1, "active": 0, "failed": 1}
    )
    _append_failed_attempt_pod(items, "d0.dev/operational-job", "backup")

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.status is CheckStatus.PASS


@pytest.mark.parametrize(
    ("status", "remove_pod"),
    [
        ({"succeeded": 1, "active": 1, "failed": 1}, False),
        ({"succeeded": 0, "active": 0, "failed": 0}, False),
        ({"succeeded": 0, "active": 0, "failed": 3}, False),
        ({"succeeded": 1, "active": 0, "failed": 0}, True),
    ],
)
def test_active_never_successful_exhausted_and_stale_cronjob_history_fails(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
    status: dict[str, int],
    remove_pod: bool,
) -> None:
    items = copy.deepcopy(healthy_live_items)
    _append_runtime_job(items, production_overlay.namespace, status)
    if remove_pod:
        items = [
            item
            for item in items
            if not (
                item["kind"] == "Pod"
                and "d0.dev/operational-job" in item["metadata"].get("labels", {})
            )
        ]

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed


def test_live_environment_and_secret_reference_drift_fail_with_healthy_images(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    changed_objects = [
        next(
            item
            for item in items
            if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
        ),
        next(
            item
            for item in items
            if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
        ),
    ]
    for item in changed_objects:
        pod = item["spec"]["template"] if item["kind"] == "Deployment" else item
        environment = pod["spec"]["containers"][0]["env"]
        next(value for value in environment if value["name"] == "API_MODE")["value"] = "obsolete"
        secret = next(value for value in environment if value["name"] == "D0_SECRET_API_DATABASE")
        secret["valueFrom"]["secretKeyRef"]["name"] = "obsolete-secret-reference"
        secret["valueFrom"]["secretKeyRef"]["key"] = "obsolete-key"

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    detail = report.results[-1].detail
    assert report.failed
    assert "configuration/environment or secret references differ" in detail
    assert "obsolete-secret-reference" not in detail
    assert "obsolete-key" not in detail


def test_live_workload_and_current_pod_configuration_fingerprints_are_required(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    deployment = next(
        item
        for item in items
        if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
    )
    pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
    )
    deployment["spec"]["template"]["metadata"]["annotations"]["d0.dev/pod-config-digest"] = "0" * 64
    pod["metadata"]["annotations"]["d0.dev/pod-config-digest"] = "0" * 64

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed
    assert "pod configuration fingerprint differs" in report.results[-1].detail


def test_live_security_context_drift_fails_despite_retained_fingerprints_and_health(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    deployment = next(
        item
        for item in items
        if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
    )
    pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
    )
    for item in (deployment, pod):
        target = item["spec"]["template"] if item["kind"] == "Deployment" else item
        target["spec"]["securityContext"].update({"runAsUser": 0, "runAsNonRoot": False})

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    detail = report.results[-1].detail
    assert report.failed
    assert "renderer-owned Pod contract differs" in detail
    assert "securityContext.runAsUser" in detail
    assert "securityContext.runAsNonRoot" in detail


@pytest.mark.parametrize(
    ("field", "expected_path"),
    [
        ("resources", "spec.containers[0].resources.limits.cpu"),
        ("probes", "spec.containers[0].readinessProbe.periodSeconds"),
        ("mounts", "spec.containers[0].volumeMounts[0].mountPath"),
        ("volumes", "spec.volumes[0].emptyDir.sizeLimit"),
        ("service_accounts", "spec.serviceAccountName"),
    ],
)
def test_live_complete_pod_contract_drift_fails(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
    field: str,
    expected_path: str,
) -> None:
    items = copy.deepcopy(healthy_live_items)
    changed_objects = [
        next(
            item
            for item in items
            if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
        ),
        next(
            item
            for item in items
            if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
        ),
    ]
    for item in changed_objects:
        target = item["spec"]["template"] if item["kind"] == "Deployment" else item
        spec = target["spec"]
        container = spec["containers"][0]
        if field == "resources":
            container["resources"]["limits"]["cpu"] = "99"
        elif field == "probes":
            container["readinessProbe"]["periodSeconds"] += 1
        elif field == "mounts":
            container["volumeMounts"][0]["mountPath"] = "/obsolete"
        elif field == "volumes":
            spec["volumes"][0]["emptyDir"]["sizeLimit"] = "128Mi"
        else:
            spec["serviceAccountName"] = "obsolete-service-account"

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed
    assert expected_path in report.results[-1].detail


def test_live_statefulset_controller_hostname_and_headless_subdomain_are_accepted(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    statefulset = next(item for item in items if item["kind"] == "StatefulSet")
    pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "database"
    )
    pod["spec"].update(
        {
            "hostname": pod["metadata"]["name"],
            "subdomain": statefulset["spec"]["serviceName"],
        }
    )

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.status is CheckStatus.PASS, report.results[-1].detail


@pytest.mark.parametrize("field", ["hostname", "subdomain", "deployment"])
def test_live_wrong_or_non_statefulset_hostname_and_subdomain_fail(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
    field: str,
) -> None:
    items = copy.deepcopy(healthy_live_items)
    service = "api" if field == "deployment" else "database"
    pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == service
    )
    pod["spec"].update({"hostname": pod["metadata"]["name"], "subdomain": f"d0prod-{service}"})
    if field in {"hostname", "subdomain"}:
        pod["spec"][field] = f"wrong-{field}"

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed
    assert "renderer-owned Pod contract differs" in report.results[-1].detail
    if field != "deployment":
        assert f"spec.{field}" in report.results[-1].detail


def test_live_minikube_omits_empty_initcontainers_and_zero_probe_delays(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    """Match the healthy Kubernetes 1.34 one-service Deployment/Pod payload."""

    items = copy.deepcopy(healthy_live_items)
    changed_objects = [
        next(
            item
            for item in items
            if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-console"
        ),
        next(
            item
            for item in items
            if item["kind"] == "Pod"
            and item["metadata"]["labels"].get("d0.dev/service") == "console"
        ),
    ]
    for item in changed_objects:
        target = item["spec"]["template"] if item["kind"] == "Deployment" else item
        spec = target["spec"]
        assert spec.pop("initContainers") == []
        container = spec["containers"][0]
        for probe_name in ("livenessProbe", "readinessProbe"):
            assert container[probe_name].pop("initialDelaySeconds") == 0

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.status is CheckStatus.PASS, report.results[-1].detail


def test_live_empty_container_environment_may_be_omitted(
    healthy_live_items: list[dict[str, Any]],
) -> None:
    """An empty rendered environment has the same API meaning as an omitted field."""

    deployment = next(
        item
        for item in healthy_live_items
        if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-scheduler"
    )
    pod = next(
        item
        for item in healthy_live_items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "scheduler"
    )
    expected = copy.deepcopy(deployment["spec"]["template"]["spec"])
    # Model a catalog without service-discovery variables; the full fixture now has them.
    expected["containers"][0]["env"] = []
    actual = copy.deepcopy(pod["spec"])
    actual["containers"][0].pop("env")

    assert _normalize_live_pod_spec(expected, expected) == _normalize_live_pod_spec(
        expected, actual, live_pod=True
    )


@pytest.mark.parametrize(
    ("field", "expected_path"),
    [
        ("initContainers", "spec.initContainers"),
        ("startupProbe", "spec.containers[0].startupProbe.initialDelaySeconds"),
        ("env", "spec.containers[0].env"),
    ],
)
def test_live_missing_nonempty_configuration_and_nonzero_probe_delay_still_fail(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
    field: str,
    expected_path: str,
) -> None:
    items = copy.deepcopy(healthy_live_items)
    changed_objects = [
        next(
            item
            for item in items
            if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
        ),
        next(
            item
            for item in items
            if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
        ),
    ]
    for item in changed_objects:
        target = item["spec"]["template"] if item["kind"] == "Deployment" else item
        spec = target["spec"]
        if field == "initContainers":
            assert spec.pop("initContainers")
        elif field == "startupProbe":
            assert spec["containers"][0]["startupProbe"].pop("initialDelaySeconds") == 30
        else:
            assert spec["containers"][0].pop("env")

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed
    assert expected_path in report.results[-1].detail


def test_live_kubernetes_defaults_and_service_account_admission_are_accepted(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    deployment = next(
        item
        for item in items
        if item["kind"] == "Deployment" and item["metadata"]["name"] == "d0prod-api"
    )
    pod = next(
        item
        for item in items
        if item["kind"] == "Pod" and item["metadata"]["labels"].get("d0.dev/service") == "api"
    )
    for item in (deployment, pod):
        target = item["spec"]["template"] if item["kind"] == "Deployment" else item
        spec = target["spec"]
        spec.update(
            {
                "dnsPolicy": "ClusterFirst",
                "schedulerName": "default-scheduler",
                "priority": 0,
                "preemptionPolicy": "PreemptLowerPriority",
                "enableServiceLinks": True,
                "serviceAccount": "d0prod-dependency-waiter",
            }
        )
        spec["securityContext"]["seccompProfile"] = {"type": "RuntimeDefault"}
        for container in [*spec["initContainers"], *spec["containers"]]:
            container.update(
                {
                    "terminationMessagePath": "/dev/termination-log",
                    "terminationMessagePolicy": "File",
                }
            )
            container["securityContext"]["procMount"] = "Default"
            container["resources"]["requests"].update({"cpu": "0.25", "memory": "268435456"})
            for port in container.get("ports", []):
                port["protocol"] = "TCP"
            for probe_name in ("startupProbe", "readinessProbe", "livenessProbe"):
                if probe_name in container:
                    container[probe_name]["successThreshold"] = 1
    pod["spec"].update(
        {
            "nodeName": "minikube",
            "tolerations": [
                {
                    "key": "node.kubernetes.io/not-ready",
                    "operator": "Exists",
                    "effect": "NoExecute",
                    "tolerationSeconds": 300,
                }
            ],
        }
    )
    token_volume = {
        "name": "kube-api-access-abcde",
        "projected": {
            "sources": [
                {"serviceAccountToken": {"expirationSeconds": 3607, "path": "token"}},
                {
                    "configMap": {
                        "name": "kube-root-ca.crt",
                        "items": [{"key": "ca.crt", "path": "ca.crt"}],
                    }
                },
                {
                    "downwardAPI": {
                        "items": [
                            {"path": "namespace", "fieldRef": {"fieldPath": "metadata.namespace"}}
                        ]
                    }
                },
            ]
        },
    }
    pod["spec"]["volumes"].append(token_volume)
    for container in [*pod["spec"]["initContainers"], *pod["spec"]["containers"]]:
        container["volumeMounts"].append(
            {
                "name": "kube-api-access-abcde",
                "mountPath": "/var/run/secrets/kubernetes.io/serviceaccount",
                "readOnly": True,
            }
        )

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.status is CheckStatus.PASS, report.results[-1].detail


def test_successful_retried_initialization_job_is_accepted_within_attempt_bound(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    initialization = next(item for item in items if item["kind"] == "Job")
    initialization["status"].update({"succeeded": 1, "active": 0, "failed": 1})
    _append_failed_attempt_pod(items, "d0.dev/job", "initialize-database")

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.status is CheckStatus.PASS


def test_terminating_failed_retry_history_still_fails(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    initialization = next(item for item in items if item["kind"] == "Job")
    initialization["status"].update({"succeeded": 1, "active": 0, "failed": 1})
    _append_failed_attempt_pod(items, "d0.dev/job", "initialize-database")
    failed = next(item for item in items if item["metadata"]["name"].endswith("failed-attempt"))
    failed["metadata"]["deletionTimestamp"] = "2026-01-01T00:00:00Z"

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed
    assert "deletion is in progress" in report.results[-1].detail


def test_stale_initialization_success_without_a_current_successful_pod_fails(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
) -> None:
    items = [
        item
        for item in healthy_live_items
        if not (item["kind"] == "Pod" and "d0.dev/job" in item["metadata"].get("labels", {}))
    ]

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed
    assert "initialization Job has no current successful Pod" in report.results[-1].detail


@pytest.mark.parametrize(
    "status",
    [
        {"succeeded": 1, "active": 1, "failed": 1},
        {"succeeded": 0, "active": 0, "failed": 3},
        {"succeeded": 1, "active": 0, "failed": 4},
    ],
)
def test_active_exhausted_and_out_of_bounds_initialization_jobs_fail(
    catalog: DeploymentCatalog,
    production_overlay: ProductionOverlay,
    healthy_live_items: list[dict[str, Any]],
    status: dict[str, int],
) -> None:
    items = copy.deepcopy(healthy_live_items)
    initialization = next(item for item in items if item["kind"] == "Job")
    initialization["status"] = status

    report = check_production(catalog, production_overlay, live=True, runner=Runner(items=items))

    assert report.failed


def test_malformed_secret_bearing_input_is_not_echoed(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay, tmp_path: Path
) -> None:
    catalog_path = tmp_path / "catalog.yaml"
    overlay_path = tmp_path / "production.yaml"
    catalog_path.write_text(yaml.safe_dump(catalog.model_dump(mode="json")), encoding="utf-8")
    data = production_overlay.model_dump(mode="json")
    data["secrets"]["api-database"]["value"] = "unique-sensitive-value-that-must-not-leak"
    overlay_path.write_text(yaml.safe_dump(data), encoding="utf-8")
    report = check_production_paths(catalog_path, overlay_path)
    assert report.failed
    assert report.results[0].status is CheckStatus.FAIL
    assert "unique-sensitive-value-that-must-not-leak" not in report.as_text()
    assert "secrets.api-database.value" in report.as_json()
    assert "Extra inputs are not permitted" in report.as_json()
    assert all(result.status in set(CheckStatus) for result in report.results)


def test_invalid_yaml_error_does_not_include_source_lines(tmp_path: Path) -> None:
    catalog_path = tmp_path / "catalog.yaml"
    overlay_path = tmp_path / "production.yaml"
    catalog_path.write_text("services: {}\n", encoding="utf-8")
    overlay_path.write_text(
        "environment: [broken\nsecret: unique-sensitive-value\n", encoding="utf-8"
    )
    report = check_production_paths(catalog_path, overlay_path)
    assert report.failed
    assert report.results[0].detail == "invalid YAML input"
    assert "unique-sensitive-value" not in report.as_text()
