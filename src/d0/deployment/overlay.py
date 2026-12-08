# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Typed local and production Environment Overlays."""

from __future__ import annotations

import ipaddress
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit, urlunsplit

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    field_validator,
    model_validator,
)

from d0.deployment.catalog import (
    DeploymentCatalog,
    Exposure,
    Identifier,
    InitializationJob,
    OperationalJob,
    ResourceRequirements,
    SecretAlias,
    Service,
    quantity_value,
)


class OverlayModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SecretReference(OverlayModel):
    """An external reference; secret values are deliberately not representable."""

    name: str = Field(pattern=r"^[a-z0-9](?:[-a-z0-9.]{0,251}[a-z0-9])?$")
    key: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    external: bool = True
    file: str | None = None
    is_default: bool = False

    @model_validator(mode="after")
    def must_be_external(self) -> Self:
        if not self.external:
            raise ValueError("only external secret references are supported")
        if self.file is not None and (
            not self.file or "\x00" in self.file or "\n" in self.file or "\r" in self.file
        ):
            raise ValueError("local secret file references must be nonempty single-line paths")
        return self

    @property
    def looks_like_default(self) -> bool:
        normalized = f"{self.name} {self.key}".lower()
        return (
            self.is_default
            or self.name in {"default", "secret", "password", "changeme"}
            or any(
                marker in normalized
                for marker in (
                    "changeme",
                    "change-me",
                    "change_me",
                    "placeholder",
                    "d0-default",
                    "insecure",
                    "example-secret",
                    "default-secret",
                )
            )
        )


class TlsSettings(OverlayModel):
    enabled: bool = False
    verify: bool = False
    certificate_secret: str | None = None
    certificate_file: str | None = None
    private_key_file: str | None = None

    @model_validator(mode="after")
    def local_files_are_a_complete_pair(self) -> Self:
        if self.enabled and not self.certificate_secret:
            raise ValueError("enabled TLS requires an external certificate secret")
        if (self.certificate_file is None) != (self.private_key_file is None):
            raise ValueError(
                "local TLS certificate and private key files must be provided together"
            )
        for path in (self.certificate_file, self.private_key_file):
            if path is not None and (not path or "\x00" in path or "\n" in path or "\r" in path):
                raise ValueError("local TLS files must be nonempty single-line paths")
        return self


class ExposureSettings(OverlayModel):
    enabled: bool = False
    host: str = "127.0.0.1"
    port: int | None = Field(default=None, ge=1, le=65535)
    allowlist: tuple[str, ...] = ()

    @field_validator("host")
    @classmethod
    def valid_host(cls, value: str) -> str:
        return str(ipaddress.ip_address(value))

    @field_validator("allowlist")
    @classmethod
    def normalize_allowlist(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(normalize_cidr(value) for value in values))

    @model_validator(mode="after")
    def enabled_exposure_has_port(self) -> Self:
        if self.enabled and self.port is None:
            raise ValueError("enabled exposure requires a port")
        return self


class RetentionSettings(OverlayModel):
    generations: int = Field(ge=1, le=10000)
    days: int = Field(ge=1, le=3650)
    prune: bool = True
    checks: bool = True


class ScheduleSettings(OverlayModel):
    cron: str
    timezone: Literal["UTC"] = "UTC"
    starting_deadline_seconds: int = Field(ge=1, le=86400)
    timeout_seconds: int = Field(ge=1, le=86400)
    concurrency: Literal["Forbid"] = "Forbid"

    @field_validator("cron")
    @classmethod
    def finite_utc_cron(cls, value: str) -> str:
        fields = value.split()
        if len(fields) != 5:
            raise ValueError("schedule must have five cron fields")
        limits = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
        for field, (minimum, maximum) in zip(fields, limits, strict=True):
            _validate_cron_field(field, minimum, maximum)
        return " ".join(fields)


type ConfigValue = str | int | float | bool
_NAME = StringConstraints(pattern=r"^[a-z0-9](?:[-a-z0-9]{0,40}[a-z0-9])?$")


class Overlay(OverlayModel):
    """Values independent of feature selection and of the other environment."""

    environment: Literal["local", "production"]
    modules: frozenset[Identifier] = frozenset()
    namespace: Annotated[str, _NAME] = "d0-local"
    release: Annotated[str, _NAME] = "d0"
    images: dict[Identifier, str] = {}
    utility_image: str = (
        "bitnami/kubectl@sha256:2e3118eead7cc4090a4a682f39b6532e8788955b3560e24694255d5bf6760e07"
    )
    replicas: dict[Identifier, Annotated[int, Field(ge=0, le=100)]] = {}
    resources: dict[Identifier, ResourceRequirements] = {}
    volume_sizes: dict[Identifier, str] = {}
    config: dict[str, ConfigValue] = {}
    secrets: dict[SecretAlias, SecretReference] = {}
    public_origins: tuple[str, ...] = ()
    tls: TlsSettings = TlsSettings()
    exposures: dict[Identifier, ExposureSettings] = {}
    trusted_proxies: tuple[str, ...] = ()
    trusted_proxy_count: int = Field(default=0, ge=0, le=32)
    control_plane_cidrs: tuple[str, ...] = ("10.96.0.1/32",)
    control_plane_port: int = Field(default=443, ge=1, le=65535)
    schedules: dict[Identifier, ScheduleSettings] = {}
    retention: RetentionSettings | None = None
    source_mounts: bool = False
    debug: bool = False
    rollout_revision: str = Field(default="1", pattern=r"^[A-Za-z0-9._-]{1,64}$")

    @field_validator("public_origins")
    @classmethod
    def normalize_origins(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        origins = tuple(_normalize_origin(value) for value in values)
        if len(set(origins)) != len(origins):
            raise ValueError("public origins must be unique")
        hosts = [urlsplit(origin).netloc for origin in origins]
        if len(set(hosts)) != len(hosts):
            raise ValueError("public origin host/port combinations must be unique")
        return origins

    @field_validator("trusted_proxies")
    @classmethod
    def normalize_trusted_proxies(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(normalize_cidr(value) for value in values))

    @field_validator("control_plane_cidrs")
    @classmethod
    def normalize_control_plane_cidrs(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(dict.fromkeys(normalize_cidr(value) for value in values))
        for value in normalized:
            network = ipaddress.ip_network(value)
            if network.prefixlen != network.max_prefixlen:
                raise ValueError("control-plane destinations must be host-only CIDRs")
        return normalized

    @field_validator("volume_sizes")
    @classmethod
    def finite_volume_sizes(cls, values: dict[str, str]) -> dict[str, str]:
        for name, value in values.items():
            if not re.fullmatch(r"[0-9]+(?:Ki|Mi|Gi|Ti)?", value):
                raise ValueError(f"volume {name} has an invalid size")
            if quantity_value(value, memory=True) <= 0:
                raise ValueError(f"volume {name} size must be positive")
        return values

    @field_validator("config")
    @classmethod
    def configuration_is_nonsensitive(
        cls, values: dict[str, ConfigValue]
    ) -> dict[str, ConfigValue]:
        for key, value in values.items():
            if re.search(r"(?:PASSWORD|PASSPHRASE|SECRET|TOKEN|PRIVATE_KEY)", key, re.I):
                raise ValueError(f"configuration key {key} must use an external secret reference")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"configuration key {key} must be finite")
            if key == "D0_AUTH_ISSUER":
                issuer_text = value if isinstance(value, str) else ""
                try:
                    issuer = urlsplit(issuer_text) if issuer_text else None
                    issuer_port = issuer.port if issuer is not None else None
                except ValueError as error:
                    raise ValueError("OIDC issuer must be a valid HTTP(S) URL") from error
                if (
                    issuer is None
                    or issuer.scheme not in {"http", "https"}
                    or not issuer.hostname
                    or issuer.username is not None
                    or issuer.password is not None
                    or issuer.query
                    or issuer.fragment
                    or any(character.isspace() for character in issuer_text)
                    or re.fullmatch(r"/auth/realms/[A-Za-z0-9_-]{1,128}", issuer.path) is None
                    or issuer.netloc.endswith(":")
                    or issuer_port == 0
                ):
                    raise ValueError(
                        "OIDC issuer must be an HTTP(S) /auth/realms/<realm> URL "
                        "without credentials, query, or fragment"
                    )
            if key == "PROMETHEUS_RETENTION_TIME":
                if not isinstance(value, str) or not re.fullmatch(
                    r"(?:[0-9]+(?:ms|s|m|h|d|w|y))+", value
                ):
                    raise ValueError("Prometheus time retention must be a positive duration")
                durations = re.findall(r"([0-9]+)(ms|s|m|h|d|w|y)", value)
                if not any(int(number) > 0 for number, _ in durations):
                    raise ValueError("Prometheus time retention must be positive")
            if key == "PROMETHEUS_RETENTION_SIZE":
                size = (
                    re.fullmatch(r"([0-9]+)(?:B|KB|KiB|MB|MiB|GB|GiB|TB|TiB|PB|PiB|EB|EiB)", value)
                    if isinstance(value, str)
                    else None
                )
                if size is None:
                    raise ValueError("Prometheus size retention must be a positive byte size")
                if int(size.group(1)) == 0:
                    raise ValueError("Prometheus size retention must be positive")
            matomo_bounds = {
                "MATOMO_RAW_RETENTION_DAYS": (1, 36500),
                "MATOMO_REPORT_RETENTION_MONTHS": (2, 1200),
                "MATOMO_SITE_ID": (1, 2147483647),
            }
            if key in matomo_bounds:
                minimum, maximum = matomo_bounds[key]
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or not minimum <= value <= maximum
                ):
                    raise ValueError(
                        f"configuration key {key} must be an integer from {minimum} to {maximum}"
                    )
        return values

    @model_validator(mode="after")
    def trusted_proxy_settings_agree(self) -> Self:
        if self.trusted_proxy_count != len(self.trusted_proxies):
            raise ValueError("trusted proxy count must match the normalized proxy CIDRs")
        return self


class LocalOverlay(Overlay):
    environment: Literal["local"] = "local"


class ProductionOverlay(Overlay):
    environment: Literal["production"] = "production"

    @model_validator(mode="after")
    def reject_local_or_unbounded_production_values(self) -> Self:
        if self.source_mounts:
            raise ValueError("production forbids source mounts")
        if self.debug:
            raise ValueError("production forbids debug behavior")
        for name, image in self.images.items():
            _require_immutable_image(image, f"image {name}")
        _require_immutable_image(self.utility_image, "utility image")
        if not self.public_origins:
            raise ValueError("production requires at least one explicit public origin")
        for origin in self.public_origins:
            parsed = urlsplit(origin)
            if parsed.scheme != "https":
                raise ValueError("production public origins must use HTTPS")
            try:
                address = ipaddress.ip_address(parsed.hostname or "")
            except ValueError:
                address = None
            if parsed.hostname == "localhost" or (address is not None and address.is_loopback):
                raise ValueError("production public origins must not use loopback addresses")
        issuer = self.config.get("D0_AUTH_ISSUER")
        if isinstance(issuer, str) and urlsplit(issuer).scheme != "https":
            raise ValueError("production OIDC issuer must use HTTPS")
        if not self.tls.enabled or not self.tls.verify or not self.tls.certificate_secret:
            raise ValueError("production requires enabled, verified TLS and a certificate secret")
        if self.tls.certificate_file is not None or self.tls.private_key_file is not None:
            raise ValueError("production TLS must use an external Kubernetes TLS secret")
        certificate = SecretReference(name=self.tls.certificate_secret, key="tls.crt")
        if certificate.looks_like_default:
            raise ValueError("production TLS certificate secret must not be a default")
        if any(cidr in {"0.0.0.0/0", "::/0"} for cidr in self.trusted_proxies):
            raise ValueError("production cannot trust every proxy address")
        for alias, secret in self.secrets.items():
            if secret.looks_like_default:
                raise ValueError(f"secret reference {alias} is a default or placeholder")
            if secret.file is not None:
                raise ValueError(f"production secret reference {alias} cannot use a local file")
        if self.retention is None:
            raise ValueError("production requires finite retention settings")
        if not self.retention.prune or not self.retention.checks:
            raise ValueError("production retention requires pruning and integrity checks")
        return self


type EnvironmentOverlay = LocalOverlay | ProductionOverlay
_OVERLAY_ADAPTER: TypeAdapter[EnvironmentOverlay] = TypeAdapter(
    Annotated[EnvironmentOverlay, Field(discriminator="environment")]
)


def normalize_cidr(value: str) -> str:
    """Normalize IPv4/IPv6 networks, including bare addresses as /32 and /128."""

    try:
        return str(ipaddress.ip_network(value, strict=False))
    except ValueError as error:
        raise ValueError("invalid IPv4 or IPv6 CIDR") from error


def _normalize_origin(value: str) -> str:
    if not value or any(character.isspace() for character in value):
        raise ValueError("invalid public origin")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise ValueError("invalid public origin") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or "*" in value
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
        or port == 0
    ):
        raise ValueError("public origin must be an HTTP(S) origin without credentials or path")
    host = _normalize_origin_hostname(parsed.hostname)
    if ":" in host:
        host = f"[{host}]"
    netloc = host if port is None else f"{host}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, "", "", ""))


def _normalize_origin_hostname(hostname: str) -> str:
    """Return a canonical IP or IDNA DNS host accepted by Ingress and URLs."""

    if "%" in hostname:
        raise ValueError("public origin host must not contain an IPv6 zone identifier")
    try:
        return str(ipaddress.ip_address(hostname))
    except ValueError:
        pass
    if all(character.isdigit() or character == "." for character in hostname):
        raise ValueError("public origin contains a malformed IP address")
    try:
        ascii_hostname = hostname.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError) as error:
        raise ValueError("public origin contains an invalid DNS hostname") from error
    if len(ascii_hostname) > 253 or ascii_hostname.startswith(".") or ascii_hostname.endswith("."):
        raise ValueError("public origin contains an invalid DNS hostname")
    labels = ascii_hostname.split(".")
    if any(
        not label or len(label) > 63 or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label)
        for label in labels
    ):
        raise ValueError("public origin contains an invalid DNS hostname")
    return ascii_hostname


def _require_immutable_image(image: str, name: str) -> None:
    if not re.search(r"@sha256:[0-9a-f]{64}$", image):
        raise ValueError(f"production {name} must use an immutable SHA-256 digest")


def _validate_cron_field(field: str, minimum: int, maximum: int) -> None:
    if not field or not re.fullmatch(r"[0-9*,/-]+", field):
        raise ValueError("schedule contains an invalid cron field")
    for item in field.split(","):
        base, separator, step = item.partition("/")
        if separator and (not step.isdigit() or int(step) == 0):
            raise ValueError("schedule contains an invalid cron step")
        if base == "*":
            continue
        first, dash, last = base.partition("-")
        if not first.isdigit() or (dash and not last.isdigit()):
            raise ValueError("schedule contains an invalid cron range")
        start = int(first)
        end = int(last) if dash else start
        if not minimum <= start <= maximum or not minimum <= end <= maximum or start > end:
            raise ValueError("schedule contains an out-of-range cron value")


def load_overlay(path: Path, *, expected: str | None = None) -> EnvironmentOverlay:
    """Load a strict overlay and optionally fail closed on the wrong environment."""

    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("overlay must be a mapping")
    if expected is not None and data.get("environment") != expected:
        raise ValueError(f"expected a {expected} overlay")
    return _OVERLAY_ADAPTER.validate_python(data)


def load_catalog(path: Path) -> DeploymentCatalog:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("catalog must be a mapping")
    return DeploymentCatalog.model_validate(data)


def validate_overlay(overlay: EnvironmentOverlay, catalog: DeploymentCatalog) -> list[str]:
    """Return safe, actionable source/cross-catalog violations."""

    try:
        view = catalog.select(overlay.modules)
    except ValueError as error:
        # Catalog selection currently raises only for a validated active dependency cycle.
        # Keep unrelated programmer errors visible instead of converting them into evidence.
        if not str(error).startswith("dependency cycle includes "):
            raise
        return str(error).split("; ")
    errors: list[str] = []
    production = isinstance(overlay, ProductionOverlay)
    if overlay.trusted_proxy_count != len(overlay.trusted_proxies):
        errors.append("trusted proxy count must match the normalized proxy CIDRs")
    known_modules = {
        entry.module
        for section in (
            catalog.services,
            catalog.volumes,
            catalog.jobs,
            catalog.operational_jobs,
            catalog.networks,
        )
        for entry in section.values()
    }
    errors.extend(f"unknown module {module}" for module in sorted(overlay.modules - known_modules))
    for name in view.images:
        suffix_length = 14 if name in view.jobs else 1
        if len(overlay.release) + len(name) + suffix_length > 63:
            errors.append(f"workload {name}: release/name combination exceeds Kubernetes limits")
    image_names = set(view.images)
    _check_mapping_keys(overlay.images, image_names, "images", errors, required=True)
    errors.extend(
        f"empty image for {name}"
        for name in view.images
        if name in overlay.images and not overlay.images[name]
    )
    if not overlay.utility_image:
        errors.append("dependency-wait utility image is required")
    if production and not _immutable(overlay.utility_image):
        errors.append("utility image must be pinned by SHA-256 digest")

    resource_names = set(view.images)
    _check_mapping_keys(overlay.resources, resource_names, "resources", errors, required=production)
    _check_mapping_keys(
        overlay.volume_sizes,
        set(view.retained_volumes),
        "volume sizes",
        errors,
        required=production,
    )
    _check_mapping_keys(
        overlay.schedules,
        set(view.operational_jobs),
        "schedules",
        errors,
        required=production,
    )
    _check_mapping_keys(
        overlay.secrets, set(view.secret_refs), "secret references", errors, required=True
    )
    _check_mapping_keys(
        overlay.config, set(view.config_refs), "configuration", errors, required=True
    )
    _check_mapping_keys(overlay.exposures, set(view.services), "exposure", errors)
    _check_mapping_keys(overlay.replicas, set(view.services), "replicas", errors)
    if overlay.tls.enabled and not overlay.tls.certificate_secret:
        errors.append("enabled TLS requires an external certificate secret")

    for constraint in view.replica_constraints.values():
        if overlay.replicas.get(constraint.service, 1) != constraint.replicas:
            errors.append(constraint.reason)

    for name, service in view.services.items():
        replicas = overlay.replicas.get(name, 1)
        if service.singleton and replicas != 1:
            errors.append(f"service {name} must have exactly one replica")
        elif not service.scalable and replicas != 1:
            errors.append(f"service {name} is not scalable")
        exposure = overlay.exposures.get(name, ExposureSettings())
        if exposure.enabled and service.exposure is Exposure.INTERNAL:
            errors.append(f"service {name} cannot be exposed")
        if exposure.enabled and service.exposure is Exposure.PUBLIC and not overlay.public_origins:
            errors.append(f"public service {name} requires explicit public origins")
        if (
            production
            and exposure.enabled
            and service.exposure is Exposure.PUBLIC
            and not overlay.trusted_proxies
        ):
            errors.append(f"public service {name} requires trusted controller/node CIDRs")
        if production and exposure.enabled and service.exposure is Exposure.MANAGEMENT:
            errors.append(f"production management service {name} must remain internal")
        if exposure.enabled and service.exposure is Exposure.MANAGEMENT:
            loopback = ipaddress.ip_address(exposure.host).is_loopback
            if not loopback and not exposure.allowlist:
                errors.append(f"management service {name} requires a nonempty allowlist")
            if any(cidr in {"0.0.0.0/0", "::/0"} for cidr in exposure.allowlist):
                errors.append(f"management service {name} cannot allow every source address")
    entries: tuple[tuple[str, Service | InitializationJob | OperationalJob], ...] = (
        *view.services.items(),
        *view.jobs.items(),
        *view.operational_jobs.items(),
    )
    internal_waiters = [
        (name, entry)
        for name, entry in entries
        if (entry.dependencies.services or entry.dependencies.jobs)
        and all(view.networks[network].internal for network in entry.networks)
    ]
    if internal_waiters and not overlay.control_plane_cidrs:
        errors.append("internal dependency waiters require a control-plane host CIDR")
    for name, entry in internal_waiters:
        if not any(view.networks[network].control_plane_access for network in entry.networks):
            errors.append(
                f"internal dependency waiter {name} requires control_plane_access "
                "on an attached network"
            )
    for cidr in overlay.control_plane_cidrs:
        try:
            network = ipaddress.ip_network(cidr)
        except ValueError:
            errors.append("control-plane destinations must be valid host-only CIDRs")
            break
        if network.prefixlen != network.max_prefixlen:
            errors.append("control-plane destinations must be valid host-only CIDRs")
            break
    if production and overlay.retention is None:
        errors.append("production requires finite retention")
    return errors


def _check_mapping_keys(
    values: Mapping[str, object],
    expected: set[str],
    label: str,
    errors: list[str],
    *,
    required: bool = False,
) -> None:
    missing = sorted(expected - set(values)) if required else []
    unknown = sorted(set(values) - expected)
    errors.extend(f"missing {label} for {name}" for name in missing)
    errors.extend(f"unknown {label} entry {name}" for name in unknown)


def _immutable(image: str) -> bool:
    return re.search(r"@sha256:[0-9a-f]{64}$", image) is not None
