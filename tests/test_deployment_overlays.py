# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Typed overlay guardrails and source-level negative fixtures."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from d0.deployment import (
    ExposureSettings,
    LocalOverlay,
    ProductionOverlay,
    ResourceRequirements,
    ResourceSpec,
    load_overlay,
    normalize_cidr,
    validate_overlay,
)
from d0.deployment.catalog import DeploymentCatalog


def mutate(overlay: ProductionOverlay, path: tuple[str, ...], value: Any) -> dict[str, Any]:
    data = copy.deepcopy(overlay.model_dump(mode="python"))
    target = data
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return data


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("192.0.2.10", "192.0.2.10/32"),
        ("192.0.2.10/32", "192.0.2.10/32"),
        ("2001:db8::10", "2001:db8::10/128"),
        ("2001:db8::10/128", "2001:db8::10/128"),
        ("192.0.2.15/24", "192.0.2.0/24"),
        ("2001:db8::1/64", "2001:db8::/64"),
    ],
)
def test_cidr_normalization_supports_single_ipv4_and_ipv6(value: str, expected: str) -> None:
    assert normalize_cidr(value) == expected


@pytest.mark.parametrize("value", ["not-a-cidr", "300.1.1.1", "2001:db8::1/129", "10.0.0.0/33"])
def test_invalid_cidrs_are_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="invalid IPv4 or IPv6 CIDR"):
        normalize_cidr(value)


def test_origin_normalization_handles_ipv6_and_root_slash() -> None:
    overlay = LocalOverlay(public_origins=("http://[::1]:8080/",))
    assert overlay.public_origins == ("http://[::1]:8080",)


def test_origin_host_port_pairs_are_unambiguous_for_exact_host_mapping() -> None:
    with pytest.raises(ValidationError, match="host/port combinations must be unique"):
        LocalOverlay(public_origins=("https://service.example.test", "http://service.example.test"))


def test_public_exposure_requires_explicit_origins(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    changed = local_overlay.model_copy(update={"public_origins": ()})
    assert "public service edge requires explicit public origins" in validate_overlay(
        changed, catalog
    )


def test_production_loader_rejects_local_overlay() -> None:
    with pytest.raises(ValueError, match="expected a production overlay"):
        load_overlay(Path("tests/fixtures/deployment/local.yaml"), expected="production")


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("source_mounts",), True),
        (("debug",), True),
        (("images", "edge"), "example/edge:latest"),
        (("images", "api"), "example/api:1.0.0"),
        (("utility_image",), "bitnami/kubectl:latest"),
        (("public_origins",), ["http://service.example.test"]),
        (("public_origins",), ["https://*.example.test"]),
        (("public_origins",), ["https://service.example.test/path"]),
        (("public_origins",), ["https://user@service.example.test"]),
        (("public_origins",), ["https://localhost"]),
        (("public_origins",), ["https://127.0.0.1"]),
        (("tls", "enabled"), False),
        (("tls", "verify"), False),
        (("tls", "certificate_secret"), "default-secret"),
        (("tls", "certificate_secret"), None),
        (("tls", "certificate_secret"), {"name": "prod-edge-tls", "value": "inline"}),
        (("tls", "value"), "do-not-accept-inline-secret-values"),
        (("secrets", "api-database", "is_default"), True),
        (("secrets", "api-database", "name"), "default"),
        (("secrets", "api-database", "external"), False),
        (("secrets", "api-database", "file"), ".runtime/secrets/api-database"),
        (("trusted_proxies",), ["0.0.0.0/0"]),
        (("trusted_proxies",), ["2001:db8::1/128", "not-a-cidr"]),
        (("trusted_proxy_count",), 1),
        (("control_plane_port",), 0),
        (("control_plane_port",), 65536),
        (("config", "D0_AUTH_ISSUER"), "http://keycloak.example.test/auth/realms/d0"),
        (("retention",), None),
        (("retention", "prune"), False),
        (("retention", "checks"), False),
        (("retention", "generations"), 0),
        (("retention", "days"), 0),
        (("schedules", "backup", "cron"), "61 2 * * *"),
        (("schedules", "backup", "timezone"), "Europe/Rome"),
        (("schedules", "backup", "concurrency"), "Allow"),
        (("schedules", "backup", "starting_deadline_seconds"), 0),
        (("schedules", "backup", "timeout_seconds"), 0),
        (("secrets", "api-database", "value"), "do-not-accept-inline-secret-values"),
        (("permanent_waiver",), True),
    ],
)
def test_production_model_rejects_unsafe_or_unbounded_values(
    production_overlay: ProductionOverlay, path: tuple[str, ...], value: Any
) -> None:
    with pytest.raises((ValidationError, ValueError)):
        ProductionOverlay.model_validate(mutate(production_overlay, path, value))


def test_cross_validation_rejects_missing_resources_schedules_and_sizes(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    resources = production_overlay.resources.copy()
    resources.pop("api")
    schedules = production_overlay.schedules.copy()
    schedules.clear()
    overlay = production_overlay.model_copy(
        update={"resources": resources, "schedules": schedules, "volume_sizes": {}}
    )
    errors = validate_overlay(overlay, catalog)
    assert "missing resources for api" in errors
    assert "missing schedules for backup" in errors
    assert "missing volume sizes for database-data" in errors


def test_cross_validation_rejects_unsafe_service_exposure(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    exposures = production_overlay.exposures.copy()
    exposures["api"] = ExposureSettings(
        enabled=True,
        host="0.0.0.0",  # noqa: S104 - deliberately unsafe negative fixture
        port=8000,
    )
    exposures["console"] = ExposureSettings(
        enabled=True,
        host="0.0.0.0",  # noqa: S104 - deliberately unsafe negative fixture
        port=9000,
    )
    overlay = production_overlay.model_copy(update={"exposures": exposures})
    errors = validate_overlay(overlay, catalog)
    assert "service api cannot be exposed" in errors
    assert "production management service console must remain internal" in errors


def test_management_exposure_requires_nonempty_safe_allowlist(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay
) -> None:
    exposures = local_overlay.exposures.copy()
    exposures["console"] = ExposureSettings(
        enabled=True,
        host="0.0.0.0",  # noqa: S104 - deliberately unsafe negative fixture
        port=9000,
        allowlist=("0.0.0.0/0",),
    )
    errors = validate_overlay(local_overlay.model_copy(update={"exposures": exposures}), catalog)
    assert "management service console cannot allow every source address" in errors


def test_cross_validation_rejects_singleton_scaling_and_unknown_modules(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    replicas = production_overlay.replicas.copy()
    replicas["scheduler"] = 2
    errors = validate_overlay(production_overlay.model_copy(update={"replicas": replicas}), catalog)
    assert "service scheduler must have exactly one replica" in errors
    unknown = production_overlay.model_copy(update={"modules": frozenset({"unknown"})})
    assert "unknown module unknown" in validate_overlay(unknown, catalog)


def test_sensitive_configuration_must_use_external_secret_reference() -> None:
    with pytest.raises(ValidationError, match="external secret reference"):
        LocalOverlay(config={"DATABASE_PASSWORD": "not-allowed-here"})


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("PROMETHEUS_RETENTION_TIME", "0s"),
        ("PROMETHEUS_RETENTION_TIME", "0ms0s"),
        ("PROMETHEUS_RETENTION_TIME", "-1d"),
        ("PROMETHEUS_RETENTION_TIME", "15"),
        ("PROMETHEUS_RETENTION_TIME", True),
        ("PROMETHEUS_RETENTION_SIZE", "0GB"),
        ("PROMETHEUS_RETENTION_SIZE", "-1GB"),
        ("PROMETHEUS_RETENTION_SIZE", "10"),
        ("PROMETHEUS_RETENTION_SIZE", False),
        ("MATOMO_RAW_RETENTION_DAYS", 0),
        ("MATOMO_RAW_RETENTION_DAYS", 36501),
        ("MATOMO_RAW_RETENTION_DAYS", True),
        ("MATOMO_REPORT_RETENTION_MONTHS", 1),
        ("MATOMO_REPORT_RETENTION_MONTHS", 1201),
        ("MATOMO_SITE_ID", 0),
        ("MATOMO_SITE_ID", 2147483648),
        ("D0_AUTH_ISSUER", "https://user@example.test/auth/realms/d0"),
        ("D0_AUTH_ISSUER", "https://example.test/auth/realms/d0?target=other"),
        ("D0_AUTH_ISSUER", "https://example.test/auth/realms/d0#fragment"),
        ("D0_AUTH_ISSUER", "https://example.test/auth/realms/d0/extra"),
        ("D0_AUTH_ISSUER", "ftp://example.test/auth/realms/d0"),
        ("D0_AUTH_ISSUER", True),
    ],
)
def test_telemetry_configuration_rejects_unbounded_or_malformed_values(
    key: str, value: object
) -> None:
    with pytest.raises(ValidationError):
        LocalOverlay.model_validate({"config": {key: value}})


@pytest.mark.parametrize(
    "config",
    [
        {"PROMETHEUS_RETENTION_TIME": "1d12h", "PROMETHEUS_RETENTION_SIZE": "512MiB"},
        {
            "MATOMO_RAW_RETENTION_DAYS": 30,
            "MATOMO_REPORT_RETENTION_MONTHS": 12,
            "MATOMO_SITE_ID": 2,
        },
        {"D0_AUTH_ISSUER": "http://keycloak:8080/auth/realms/d0"},
        {"D0_AUTH_ISSUER": "https://identity.example.test/auth/realms/other-realm"},
    ],
)
def test_telemetry_configuration_accepts_finite_custom_values(config: dict[str, object]) -> None:
    overlay = LocalOverlay.model_validate({"config": config})
    assert overlay.config == config


def test_resource_limits_must_be_finite_and_cover_requests() -> None:
    with pytest.raises(ValidationError, match="CPU limit"):
        ResourceRequirements(
            requests=ResourceSpec(cpu="1", memory="1Gi"),
            limits=ResourceSpec(cpu="500m", memory="2Gi"),
        )
    with pytest.raises(ValidationError, match="memory limit"):
        ResourceRequirements(
            requests=ResourceSpec(cpu="500m", memory="2Gi"),
            limits=ResourceSpec(cpu="1", memory="1Gi"),
        )
