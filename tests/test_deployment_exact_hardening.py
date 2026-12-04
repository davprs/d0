# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Final exact-artifact, source-validation, and shared-policy regressions."""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from d0.deployment import (
    Dependencies,
    DeploymentCatalog,
    LocalOverlay,
    ProductionOverlay,
    check_production,
    render_compose,
    render_helm,
    semantic_parity,
    validate_compose_artifact,
    validate_helm_artifact,
    validate_overlay,
)
from d0.deployment.audit import _compose_projection, _helm_projection


def _helm_yaml(documents: list[dict[str, Any]]) -> str:
    return yaml.safe_dump_all(documents, sort_keys=False)


def _document(documents: list[dict[str, Any]], kind: str, label: str, name: str) -> dict[str, Any]:
    return next(
        document
        for document in documents
        if document.get("kind") == kind
        and document.get("metadata", {}).get("labels", {}).get(label) == name
    )


@pytest.mark.parametrize(
    ("origin", "normalized"),
    [
        ("https://bücher.example:443/", "https://xn--bcher-kva.example:443"),
        ("http://192.0.2.10:8080/", "http://192.0.2.10:8080"),
        ("http://[2001:0db8::1]:8080", "http://[2001:db8::1]:8080"),
    ],
)
def test_public_origins_canonicalize_valid_idna_dns_and_ip_hosts(
    origin: str, normalized: str
) -> None:
    assert LocalOverlay(public_origins=(origin,)).public_origins == (normalized,)


@pytest.mark.parametrize(
    "origin",
    [
        "https://bad host.example",
        "https://bad\thost.example",
        "https://bad\nhost.example",
        "https://-bad.example",
        "https://bad-.example",
        "https://bad..example",
        "https://bad_host.example",
        "https://256.1.1.1",
        "https://127.000.000.001",
        "https://example.test:",
        "https://example.test:0",
        "https://example.test:65536",
        "https://example.test/api",
        "https://example.test?query=value",
        "https://example.test#fragment",
        "https://user@example.test",
        "https://*.example.test",
        "ftp://example.test",
        "https:///missing-host",
        "https://[fe80::1%25eth0]",
        f"https://{'a' * 64}.example",
    ],
)
def test_public_origins_reject_malformed_hosts_ports_paths_and_schemes(origin: str) -> None:
    with pytest.raises(ValidationError):
        LocalOverlay(public_origins=(origin,))


@pytest.mark.parametrize("target", ["service", "initialization-job"])
def test_active_self_dependency_is_a_failed_source_report_not_a_renderer_crash(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay, target: str
) -> None:
    if target == "service":
        api = catalog.services["api"].model_copy(
            update={"dependencies": Dependencies(services=("api",))}
        )
        cyclic = catalog.model_copy(update={"services": {**catalog.services, "api": api}})
    else:
        name = "initialize-database"
        job = catalog.jobs[name].model_copy(update={"dependencies": Dependencies(jobs=(name,))})
        cyclic = catalog.model_copy(update={"jobs": {**catalog.jobs, name: job}})

    report = check_production(cyclic, production_overlay)

    assert report.failed
    assert report.results[0].status.value == "FAIL"
    assert "dependency cycle includes" in report.results[0].detail
    assert "ValueError" not in report.as_text()


def test_local_active_and_wait_images_are_required_before_rendering(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    images = local_overlay.images.copy()
    images.pop("backup")
    changed = local_overlay.model_copy(update={"images": images, "utility_image": ""})

    errors = validate_overlay(changed, catalog)

    assert "missing images for backup" in errors
    assert "dependency-wait utility image is required" in errors
    with pytest.raises(ValueError, match="missing images for backup") as raised:
        render_compose(catalog, changed)
    assert not isinstance(raised.value, KeyError)


def test_compose_exact_audit_rejects_inline_configs_host_pid_and_bind_driver_options(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose = yaml.safe_load(render_compose(catalog, production_overlay))
    compose["configs"] = {"inline": {"content": "sensitive-inline-configuration"}}
    compose["services"]["api"]["configs"] = [{"source": "inline", "target": "/etc/config"}]
    compose["services"]["api"]["pid"] = "host"
    compose["volumes"]["database-data"]["driver"] = "local"
    compose["volumes"]["database-data"]["driver_opts"] = {
        "type": "none",
        "o": "bind",
        "device": "/host/source",
    }
    compose["services"]["database"]["volumes"][0]["driver_opts"] = {"o": "bind"}
    content = yaml.safe_dump(compose, sort_keys=False)

    errors = validate_compose_artifact(catalog, production_overlay, content)

    detail = "\n".join(errors)
    assert "configs: unexpected field" in detail
    assert "services.api.configs" in detail
    assert "services.api.pid" in detail
    assert "volumes.database-data.driver" in detail
    assert "volumes.database-data.driver_opts: unexpected field" in detail
    assert "services.database.volumes[0].driver_opts" in detail
    assert "sensitive-inline-configuration" not in detail
    assert semantic_parity(
        catalog, production_overlay, content, render_helm(catalog, production_overlay)
    )


def test_helm_exact_inventory_rejects_unlabeled_workload_and_unknown_privileged_pod(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    documents = render_helm(catalog, production_overlay).documents()
    documents.extend(
        [
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": {
                    "name": "unlabeled-rogue",
                    "namespace": production_overlay.namespace,
                },
                "spec": {},
            },
            {
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": {
                    "name": "unlabeled-privileged",
                    "namespace": production_overlay.namespace,
                },
                "spec": {
                    "containers": [
                        {
                            "name": "rogue",
                            "image": "example/rogue:latest",
                            "securityContext": {"privileged": True},
                        }
                    ]
                },
                "stringData": {"credential": "must-not-be-echoed"},
            },
        ]
    )

    errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))

    detail = "\n".join(errors)
    assert "Helm unexpected resource apps/v1 Deployment" in detail
    assert "unlabeled-rogue" in detail
    assert "Helm unexpected resource v1 Pod" in detail
    assert "unlabeled-privileged" in detail
    assert "must-not-be-echoed" not in detail


def test_helm_exact_rbac_rejects_wildcards_and_subject_or_roleref_drift(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    documents = render_helm(catalog, production_overlay).documents()
    role = next(document for document in documents if document.get("kind") == "Role")
    role["rules"][0]["apiGroups"] = ["*"]
    role["rules"][0]["resources"] = ["*"]
    role["rules"][0]["verbs"] = ["*"]
    binding = next(document for document in documents if document.get("kind") == "RoleBinding")
    binding["roleRef"]["name"] = "cluster-admin"
    binding["subjects"][0]["name"] = "default"

    errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))

    detail = "\n".join(errors)
    assert "rules[0].apiGroups[0]" in detail
    assert "rules[0].resources[0]" in detail
    assert "rules[0].verbs[0]" in detail
    assert "roleRef.name" in detail
    assert "subjects[0].name" in detail


def test_job_network_policies_and_declared_network_access_have_cross_target_parity(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose_yaml = render_compose(catalog, production_overlay)
    compose = yaml.safe_load(compose_yaml)
    chart = render_helm(catalog, production_overlay)
    documents = chart.documents()
    policies = [document for document in documents if document.get("kind") == "NetworkPolicy"]
    initialization = _document(documents, "Job", "d0.dev/job", "initialize-database")
    operational = _document(documents, "CronJob", "d0.dev/operational-job", "backup")
    initialization_policy = _document(
        policies, "NetworkPolicy", "d0.dev/job", "initialize-database"
    )
    operational_policy = _document(policies, "NetworkPolicy", "d0.dev/operational-job", "backup")
    database_policy = _document(policies, "NetworkPolicy", "d0.dev/service", "database")

    assert len(policies) == 7
    for name, job, policy in (
        ("initialize-database", initialization, initialization_policy),
        ("backup", operational, operational_policy),
    ):
        pod = (
            job["spec"]["template"]
            if name == "initialize-database"
            else job["spec"]["jobTemplate"]["spec"]["template"]
        )
        assert policy["spec"]["podSelector"] == {
            "matchLabels": {
                "d0.dev/job" if name == "initialize-database" else "d0.dev/operational-job": name
            }
        }
        assert policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
        job_sources = policy["spec"]["ingress"][0]["from"]
        assert {"podSelector": {"matchLabels": {"d0.dev/service": "edge"}}} in job_sources
        assert pod["metadata"]["annotations"]["d0.dev/networks"] == "backend"
        assert compose["services"][name]["networks"] == ["backend"]
    sources = database_policy["spec"]["ingress"][0]["from"]
    assert {"podSelector": {"matchLabels": {"d0.dev/job": "initialize-database"}}} in sources
    assert {"podSelector": {"matchLabels": {"d0.dev/operational-job": "backup"}}} in sources
    assert semantic_parity(catalog, production_overlay, compose_yaml, chart) == []

    initialization_policy["spec"]["ingress"] = [{}]
    errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))
    assert "Helm initialize-database: NetworkPolicy rules/CIDR policy differ" in errors


def test_internal_network_egress_is_least_privilege_and_matches_compose(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose_yaml = render_compose(catalog, production_overlay)
    compose = yaml.safe_load(compose_yaml)
    chart = render_helm(catalog, production_overlay)
    documents = chart.documents()
    internal = ("api", "database", "scheduler", "console", "initialize-database", "backup")
    waiter_workloads = {"api", "scheduler", "initialize-database", "backup"}

    assert compose["networks"]["backend"]["internal"] is True
    for name in internal:
        label = (
            "d0.dev/service"
            if name in catalog.services
            else ("d0.dev/job" if name in catalog.jobs else "d0.dev/operational-job")
        )
        policy = _document(documents, "NetworkPolicy", label, name)
        assert policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
        egress = policy["spec"]["egress"]
        destinations = [
            destination
            for rule in egress
            for destination in rule.get("to", [])
            if "podSelector" in destination and "namespaceSelector" not in destination
        ]
        assert destinations, name
        assert all(
            len(destination["podSelector"]["matchLabels"]) == 1
            and next(iter(destination["podSelector"]["matchLabels"])).startswith("d0.dev/")
            for destination in destinations
        )
        dns = next(
            rule
            for rule in egress
            if any(
                destination.get("namespaceSelector", {})
                .get("matchLabels", {})
                .get("kubernetes.io/metadata.name")
                == "kube-system"
                for destination in rule.get("to", [])
            )
        )
        assert dns["ports"] == [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]
        control_plane = [
            destination["ipBlock"]["cidr"]
            for rule in egress
            for destination in rule.get("to", [])
            if "ipBlock" in destination
        ]
        assert control_plane == (["10.96.0.1/32"] if name in waiter_workloads else [])
        if name in waiter_workloads:
            api_rule = next(
                rule for rule in egress if any("ipBlock" in item for item in rule.get("to", []))
            )
            assert api_rule["ports"] == [{"protocol": "TCP", "port": 443}]
        assert not any("to" not in rule for rule in egress)

    edge = _document(documents, "NetworkPolicy", "d0.dev/service", "edge")
    assert edge["spec"]["policyTypes"] == ["Ingress"]
    assert "egress" not in edge["spec"]
    compose_projection = _compose_projection(compose)
    helm_projection = _helm_projection(documents, production_overlay.release)
    for name in (*internal, "edge"):
        assert compose_projection["networkEgress"][name] == helm_projection["networkEgress"][name]
    assert compose_projection["networkEgress"]["database"]["external"] is False
    assert compose_projection["networkEgress"]["edge"]["external"] is True
    assert "d0.dev/service=api" in helm_projection["networkEgress"]["database"]["destinations"]
    assert semantic_parity(catalog, production_overlay, compose_yaml, chart) == []

    database = _document(documents, "NetworkPolicy", "d0.dev/service", "database")
    database["spec"]["egress"].append({"to": [{"ipBlock": {"cidr": "0.0.0.0/0"}}]})
    errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))
    assert "Helm database: NetworkPolicy rules/CIDR policy differ" in errors
    tampered_projection = _helm_projection(documents, production_overlay.release)
    assert tampered_projection["networkEgress"]["database"]["external"] is True
    assert (
        tampered_projection["networkEgress"]["database"]
        != compose_projection["networkEgress"]["database"]
    )


def test_internal_waiters_require_explicit_control_plane_network_access(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    backend = catalog.networks["backend"].model_copy(update={"control_plane_access": False})
    changed = catalog.model_copy(update={"networks": {**catalog.networks, "backend": backend}})

    errors = validate_overlay(production_overlay, changed)

    assert (
        "internal dependency waiter api requires control_plane_access on an attached network"
        in errors
    )
    without_destination = production_overlay.model_copy(update={"control_plane_cidrs": ()})
    assert "internal dependency waiters require a control-plane host CIDR" in validate_overlay(
        without_destination, changed
    )


def test_explicit_control_plane_rule_is_waiter_only_and_preserves_parity(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    assert validate_overlay(production_overlay, catalog) == []
    compose = render_compose(catalog, production_overlay)
    chart = render_helm(catalog, production_overlay)
    documents = chart.documents()
    api = _document(documents, "NetworkPolicy", "d0.dev/service", "api")
    database = _document(documents, "NetworkPolicy", "d0.dev/service", "database")

    api_rules = [
        rule
        for rule in api["spec"]["egress"]
        if any("ipBlock" in destination for destination in rule.get("to", []))
    ]
    assert api_rules == [
        {
            "to": [{"ipBlock": {"cidr": "10.96.0.1/32"}}],
            "ports": [{"protocol": "TCP", "port": 443}],
        }
    ]
    assert all(
        "ipBlock" not in destination
        for rule in database["spec"]["egress"]
        for destination in rule.get("to", [])
    )
    assert semantic_parity(catalog, production_overlay, compose, chart) == []


def test_control_plane_endpoint_drives_waiter_environment_and_egress_port(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    overlay = production_overlay.model_copy(
        update={"control_plane_cidrs": ("192.0.2.20/32",), "control_plane_port": 8443}
    )
    documents = render_helm(catalog, overlay).documents()

    for kind, label, name in (
        ("Deployment", "d0.dev/service", "api"),
        ("Job", "d0.dev/job", "initialize-database"),
        ("CronJob", "d0.dev/operational-job", "backup"),
    ):
        workload = _document(documents, kind, label, name)
        pod_spec = workload["spec"]
        if kind == "CronJob":
            pod_spec = pod_spec["jobTemplate"]["spec"]
        waiters = pod_spec["template"]["spec"]["initContainers"]
        assert waiters
        for waiter in waiters:
            environment = {item["name"]: item.get("value") for item in waiter["env"]}
            assert environment["KUBERNETES_SERVICE_HOST"] == "192.0.2.20"
            assert environment["KUBERNETES_SERVICE_PORT"] == "8443"

    api = _document(documents, "NetworkPolicy", "d0.dev/service", "api")
    control_plane_rule = next(
        rule
        for rule in api["spec"]["egress"]
        if any("ipBlock" in destination for destination in rule.get("to", []))
    )
    assert control_plane_rule == {
        "to": [{"ipBlock": {"cidr": "192.0.2.20/32"}}],
        "ports": [{"protocol": "TCP", "port": 8443}],
    }
    assert (
        semantic_parity(catalog, overlay, render_compose(catalog, overlay), _helm_yaml(documents))
        == []
    )


def test_control_plane_egress_requires_host_only_explicit_destinations(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    with pytest.raises(ValidationError, match="host-only CIDRs"):
        ProductionOverlay.model_validate(
            {**production_overlay.model_dump(), "control_plane_cidrs": ("10.96.0.0/16",)}
        )
    bypassed_validation = production_overlay.model_copy(
        update={"control_plane_cidrs": ("10.96.0.0/16",)}
    )
    assert "control-plane destinations must be valid host-only CIDRs" in validate_overlay(
        bypassed_validation, catalog
    )
    without_destination = production_overlay.model_copy(update={"control_plane_cidrs": ()})
    assert "internal dependency waiters require a control-plane host CIDR" in validate_overlay(
        without_destination, catalog
    )


def test_proxy_and_management_policy_are_shared_by_compose_and_helm(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    compose_yaml = render_compose(catalog, local_overlay)
    compose = yaml.safe_load(compose_yaml)
    chart = render_helm(catalog, local_overlay)
    console = _document(chart.documents(), "Deployment", "d0.dev/service", "console")
    edge = _document(chart.documents(), "Deployment", "d0.dev/service", "edge")
    console_environment = {
        item["name"]: item.get("value")
        for item in console["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    edge_environment = {
        item["name"]: item.get("value")
        for item in edge["spec"]["template"]["spec"]["containers"][0]["env"]
    }

    for name in ("edge", "console"):
        environment = compose["services"][name]["environment"]
        assert yaml.safe_load(environment["D0_TRUSTED_PROXIES"]) == []
        assert environment["D0_TRUSTED_PROXY_COUNT"] == "0"
    assert yaml.safe_load(
        compose["services"]["console"]["environment"]["D0_EXPOSURE_ALLOWLIST"]
    ) == ["127.0.0.1/32"]
    assert console_environment["D0_EXPOSURE_ALLOWLIST"] == '["127.0.0.1/32"]'
    assert console_environment["D0_TRUSTED_PROXY_COUNT"] == "0"
    assert edge_environment["D0_TRUSTED_PROXY_COUNT"] == "0"
    assert semantic_parity(catalog, local_overlay, compose_yaml, chart) == []


def test_proxy_policy_consistency_is_also_checked_at_the_validation_boundary(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    changed = local_overlay.model_copy(update={"trusted_proxy_count": 1})
    assert "trusted proxy count must match the normalized proxy CIDRs" in validate_overlay(
        changed, catalog
    )


def test_proxy_policy_drift_fails_exact_audits_on_both_targets(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose = yaml.safe_load(render_compose(catalog, production_overlay))
    compose["services"]["edge"]["environment"]["D0_TRUSTED_PROXY_COUNT"] = "99"
    compose_errors = validate_compose_artifact(
        catalog, production_overlay, yaml.safe_dump(compose, sort_keys=False)
    )
    assert "Compose edge: configuration/health/secret environment differs" in compose_errors

    documents = render_helm(catalog, production_overlay).documents()
    edge = _document(documents, "Deployment", "d0.dev/service", "edge")
    environment = edge["spec"]["template"]["spec"]["containers"][0]["env"]
    trusted = next(item for item in environment if item["name"] == "D0_TRUSTED_PROXIES")
    trusted["value"] = '["0.0.0.0/0"]'
    helm_errors = validate_helm_artifact(catalog, production_overlay, _helm_yaml(documents))
    assert "Helm edge: configuration/external secret semantics differ" in helm_errors


def test_public_network_policy_uses_controller_sources_not_original_client_cidrs(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose_yaml = render_compose(catalog, production_overlay)
    chart = render_helm(catalog, production_overlay)
    documents = chart.documents()
    policy = _document(documents, "NetworkPolicy", "d0.dev/service", "edge")
    ingress = _document(documents, "Ingress", "d0.dev/service", "edge")

    actual_sources = [
        source["ipBlock"]["cidr"]
        for rule in policy["spec"]["ingress"]
        for source in rule.get("from", [])
        if "ipBlock" in source
    ]
    assert actual_sources == list(production_overlay.trusted_proxies)
    assert set(actual_sources).isdisjoint(production_overlay.exposures["edge"].allowlist)
    annotations = ingress["metadata"]["annotations"]
    assert annotations["nginx.ingress.kubernetes.io/whitelist-source-range"].split(",") == list(
        production_overlay.exposures["edge"].allowlist
    )
    compose_projection = _compose_projection(yaml.safe_load(compose_yaml))
    helm_projection = _helm_projection(documents, production_overlay.release)
    for projection in (compose_projection, helm_projection):
        assert projection["exposurePolicy"]["edge"]["allowlist"] == list(
            production_overlay.exposures["edge"].allowlist
        )
        assert (
            f"cidr={production_overlay.trusted_proxies[0]}" in projection["networkAccess"]["edge"]
        )
        assert (
            f"cidr={production_overlay.exposures['edge'].allowlist[0]}"
            not in projection["networkAccess"]["edge"]
        )
    assert semantic_parity(catalog, production_overlay, compose_yaml, chart) == []

    without_controller = production_overlay.model_copy(
        update={"trusted_proxies": (), "trusted_proxy_count": 0}
    )
    assert "public service edge requires trusted controller/node CIDRs" in validate_overlay(
        without_controller, catalog
    )
    policy["spec"]["ingress"].append(
        {"from": [{"ipBlock": {"cidr": production_overlay.exposures["edge"].allowlist[0]}}]}
    )
    assert "Helm edge: NetworkPolicy rules/CIDR policy differ" in validate_helm_artifact(
        catalog, production_overlay, _helm_yaml(documents)
    )


def test_network_parity_uses_actual_shared_network_reachability_for_services_and_jobs(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    compose = yaml.safe_load(render_compose(catalog, production_overlay))
    documents = render_helm(catalog, production_overlay).documents()
    compose_projection = _compose_projection(compose)
    helm_projection = _helm_projection(documents, production_overlay.release)

    for target in (
        "edge",
        "api",
        "database",
        "scheduler",
        "console",
        "initialize-database",
        "backup",
    ):
        assert (
            compose_projection["networkAccess"][target] == helm_projection["networkAccess"][target]
        )
    assert "d0.dev/service=edge" in compose_projection["networkAccess"]["database"]
    assert "d0.dev/service=edge" in helm_projection["networkAccess"]["database"]
    for job in ("initialize-database", "backup"):
        assert "d0.dev/service=edge" in compose_projection["networkAccess"][job]
        assert "d0.dev/service=edge" in helm_projection["networkAccess"][job]
        policy = _document(
            documents,
            "NetworkPolicy",
            "d0.dev/job" if job == "initialize-database" else "d0.dev/operational-job",
            job,
        )
        assert policy["spec"]["policyTypes"] == ["Ingress", "Egress"]
        assert policy["spec"]["ingress"]


def test_shared_network_policy_does_not_bridge_edge_only_and_backend_workloads(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    console = catalog.services["console"].model_copy(update={"networks": ("edge",)})
    changed = catalog.model_copy(update={"services": {**catalog.services, "console": console}})
    compose = yaml.safe_load(render_compose(changed, production_overlay))
    documents = render_helm(changed, production_overlay).documents()
    compose_projection = _compose_projection(compose)
    helm_projection = _helm_projection(documents, production_overlay.release)

    for target in ("database", "initialize-database", "backup", "edge"):
        assert (
            compose_projection["networkAccess"][target] == helm_projection["networkAccess"][target]
        )
    for target in ("database", "initialize-database", "backup"):
        assert "d0.dev/service=console" not in helm_projection["networkAccess"][target]
    assert "d0.dev/service=console" in helm_projection["networkAccess"]["edge"]


def test_pod_configuration_fingerprints_are_deterministic_and_cover_config_and_secret_refs(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    documents = render_helm(catalog, production_overlay).documents()
    api = _document(documents, "Deployment", "d0.dev/service", "api")
    baseline = api["spec"]["template"]["metadata"]["annotations"]["d0.dev/pod-config-digest"]
    assert len(baseline) == 64
    assert int(baseline, 16) >= 0
    assert documents == render_helm(catalog, production_overlay).documents()
    for document in documents:
        if document.get("kind") not in {"Deployment", "StatefulSet", "Job", "CronJob"}:
            continue
        spec = document["spec"]
        pod = (
            spec["template"]
            if document["kind"] != "CronJob"
            else spec["jobTemplate"]["spec"]["template"]
        )
        assert len(pod["metadata"]["annotations"]["d0.dev/pod-config-digest"]) == 64

    changed_config = production_overlay.model_copy(
        update={"config": {**production_overlay.config, "API_MODE": "changed-mode"}}
    )
    changed_api = _document(
        render_helm(catalog, changed_config).documents(), "Deployment", "d0.dev/service", "api"
    )
    changed_digest = changed_api["spec"]["template"]["metadata"]["annotations"][
        "d0.dev/pod-config-digest"
    ]
    assert changed_digest != baseline

    changed_secret = production_overlay.secrets["api-database"].model_copy(
        update={"name": "different-external-reference", "key": "different-key"}
    )
    changed_secrets = production_overlay.model_copy(
        update={"secrets": {**production_overlay.secrets, "api-database": changed_secret}}
    )
    secret_api = _document(
        render_helm(catalog, changed_secrets).documents(), "Deployment", "d0.dev/service", "api"
    )
    secret_digest = secret_api["spec"]["template"]["metadata"]["annotations"][
        "d0.dev/pod-config-digest"
    ]
    assert secret_digest != baseline
    assert "different-external-reference" not in secret_digest


@pytest.mark.parametrize("origin", ["https://192.0.2.10", "https://[2001:db8::10]"])
def test_production_ingress_renders_ip_public_origins_as_hostless_rules(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay, origin: str
) -> None:
    changed = production_overlay.model_copy(update={"public_origins": (origin,)})

    assert validate_overlay(changed, catalog) == []
    chart = render_helm(catalog, changed)
    ingress = _document(chart.documents(), "Ingress", "d0.dev/service", "edge")
    assert len(ingress["spec"]["rules"]) == 1
    assert "host" not in ingress["spec"]["rules"][0]
    assert ingress["spec"]["tls"] == [{"secretName": changed.tls.certificate_secret}]
    assert semantic_parity(catalog, changed, render_compose(catalog, changed), chart) == []


def test_production_ingress_retains_tls_for_mixed_ip_and_dns_origins(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    changed = production_overlay.model_copy(
        update={"public_origins": ("https://192.0.2.10", "https://app.example.com")}
    )

    chart = render_helm(catalog, changed)
    ingress = _document(chart.documents(), "Ingress", "d0.dev/service", "edge")
    assert [rule.get("host") for rule in ingress["spec"]["rules"]] == [
        None,
        "app.example.com",
    ]
    assert ingress["spec"]["tls"] == [
        {"hosts": ["app.example.com"], "secretName": changed.tls.certificate_secret},
        {"secretName": changed.tls.certificate_secret},
    ]
    assert semantic_parity(catalog, changed, render_compose(catalog, changed), chart) == []


@pytest.mark.parametrize("origin", ["http://192.0.2.10:8080", "http://[2001:db8::10]:8080"])
def test_local_ingress_renders_ip_public_origins_as_hostless_rules(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay, origin: str
) -> None:
    changed = local_overlay.model_copy(update={"public_origins": (origin,)})

    assert validate_overlay(changed, catalog) == []
    chart = render_helm(catalog, changed)
    ingress = _document(chart.documents(), "Ingress", "d0.dev/service", "edge")
    assert len(ingress["spec"]["rules"]) == 1
    assert "host" not in ingress["spec"]["rules"][0]
    assert semantic_parity(catalog, changed, render_compose(catalog, changed), chart) == []


def test_production_ingress_still_accepts_https_dns_origins(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    assert validate_overlay(production_overlay, catalog) == []
    assert render_helm(catalog, production_overlay).documents()
