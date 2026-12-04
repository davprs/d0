# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Expected Matrix parsing, canonical identities, and exhaustive sharding."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from d0.acceptance.canonical import (
    ContractError,
    JsonObject,
    canonical_bytes,
    compact_json_bytes,
    read_json,
    sha256_bytes,
)
from d0.acceptance.schema import validate_schema
from d0.paths import validate_relative_path

MATRIX_SCHEMA = "expected-matrix-v1.schema.json"


@dataclass(frozen=True)
class Selection:
    """The complete and only input to a Supported Configuration identity."""

    features: tuple[str, ...]
    variants: tuple[tuple[str, str], ...]

    @classmethod
    def from_json(cls, value: JsonObject) -> Selection:
        variants = cast(dict[str, str], value["variants"])
        return cls(
            features=tuple(cast(list[str], value["features"])),
            variants=tuple(sorted(variants.items())),
        )

    @property
    def variant_map(self) -> dict[str, str]:
        return dict(self.variants)

    def as_json(self) -> JsonObject:
        return {"features": list(self.features), "variants": self.variant_map}

    @property
    def id(self) -> str:
        return configuration_id(self.features, self.variant_map)


@dataclass(frozen=True)
class PruningAssertion:
    path: str
    present: bool


@dataclass(frozen=True)
class CheckDefinition:
    pack: str
    name: str
    kind: str
    required: bool
    requires_feature: str | None
    assertions: tuple[PruningAssertion, ...] = ()
    path: str | None = None
    expected: str | None = None
    command: tuple[str, ...] = ()
    phase: str | None = None
    live: bool = False
    timeout_seconds: int = 300

    @property
    def ref(self) -> str:
        return f"{self.pack}/{self.name}"

    def applicable(self, selection: Selection) -> bool:
        selected_modules = {*selection.features, *selection.variant_map.values()}
        return self.requires_feature is None or self.requires_feature in selected_modules

    def required_for(self, *, applicable: bool, live: bool) -> bool:
        if applicable and self.live:
            return live
        return self.required

    @property
    def requires_browser_evidence(self) -> bool:
        return self.live and self.ref == "angular/production-browser"


@dataclass(frozen=True)
class Configuration:
    selection: Selection
    checks: tuple[str, ...]

    @property
    def id(self) -> str:
        return self.selection.id


@dataclass(frozen=True)
class ExpectedMatrix:
    matrix_id: str
    digest: str
    raw: JsonObject
    checks: Mapping[str, CheckDefinition]
    configurations: tuple[Configuration, ...]

    @classmethod
    def load(cls, path: Path) -> ExpectedMatrix:
        raw = read_json(path)
        validate_schema(raw, MATRIX_SCHEMA)
        actual = path.read_bytes()
        expected = canonical_bytes(raw)
        if actual != expected:
            raise ContractError(
                f"Expected Matrix is not canonical JSON: {path}; "
                "serialize with d0.acceptance.canonical.write_json"
            )
        return cls.from_json(raw)

    @classmethod
    def from_json(cls, raw: JsonObject) -> ExpectedMatrix:
        """Build from an already decoded document, primarily for adapter tests."""
        validate_schema(raw, MATRIX_SCHEMA)
        checks: dict[str, CheckDefinition] = {}
        packs = cast(dict[str, JsonObject], raw["packs"])
        for pack_name, pack in packs.items():
            pack_checks = cast(dict[str, JsonObject], pack["checks"])
            for check_name, value in pack_checks.items():
                _validate_check_fields(pack_name, check_name, value)
                assertions = tuple(
                    PruningAssertion(
                        path=cast(str, assertion["path"]),
                        present=cast(bool, assertion["present"]),
                    )
                    for assertion in cast(list[JsonObject], value.get("assertions", []))
                )
                command = tuple(cast(list[str], value.get("command", [])))
                check = CheckDefinition(
                    pack=pack_name,
                    name=check_name,
                    kind=cast(str, value["kind"]),
                    required=cast(bool, value["required"]),
                    requires_feature=cast(str | None, value["requires_feature"]),
                    assertions=assertions,
                    path=cast(str | None, value.get("path")),
                    expected=cast(str | None, value.get("expected")),
                    command=command,
                    phase=cast(str | None, value.get("phase")),
                    live=cast(bool, value.get("live", False)),
                    timeout_seconds=cast(int, value.get("timeout_seconds", 300)),
                )
                _validate_check_paths(check)
                checks[check.ref] = check

        configurations: list[Configuration] = []
        seen_ids: set[str] = set()
        for value in cast(list[JsonObject], raw["configurations"]):
            selection = Selection.from_json(value)
            if tuple(sorted(selection.features)) != selection.features:
                raise ContractError(f"features are not sorted for {selection.id}")
            if selection.id in seen_ids:
                raise ContractError(f"duplicate configuration identity: {selection.id}")
            seen_ids.add(selection.id)
            config_checks = tuple(cast(list[str], value["checks"]))
            expected_check_count = cast(int, value["expected_check_count"])
            if expected_check_count != len(config_checks):
                raise ContractError(
                    f"configuration {selection.id} declares {expected_check_count} checks, "
                    f"found {len(config_checks)}"
                )
            for ref in config_checks:
                if ref not in checks:
                    raise ContractError(f"unknown pack check reference: {ref}")
            configurations.append(Configuration(selection=selection, checks=config_checks))

        configurations.sort(key=lambda configuration: configuration.id)
        expected_count = cast(int, raw["expected_configuration_count"])
        if expected_count != len(configurations):
            raise ContractError(
                f"Expected Matrix count is {expected_count}, "
                f"found {len(configurations)} configurations"
            )
        known_modules = {
            module
            for configuration in configurations
            for module in (
                *configuration.selection.features,
                *configuration.selection.variant_map.values(),
            )
        }
        for check in checks.values():
            if check.requires_feature is not None and check.requires_feature not in known_modules:
                raise ContractError(
                    f"unknown required feature {check.requires_feature} in {check.ref}"
                )
        return cls(
            matrix_id=cast(str, raw["matrix_id"]),
            digest=sha256_bytes(canonical_bytes(raw)),
            raw=raw,
            checks=checks,
            configurations=tuple(configurations),
        )

    def configuration(self, configuration_id_value: str) -> Configuration:
        for configuration in self.configurations:
            if configuration.id == configuration_id_value:
                return configuration
        raise ContractError(f"unknown configuration: {configuration_id_value}")

    def shard(self, index: int, count: int) -> tuple[Configuration, ...]:
        """Partition every configuration exactly once; this never samples."""
        if count < 1:
            raise ContractError("shard count must be at least 1")
        if index < 0 or index >= count:
            raise ContractError("shard index must be in [0, shard count)")
        return tuple(
            configuration
            for position, configuration in enumerate(self.configurations)
            if position % count == index
        )


def configuration_id(features: Iterable[str], variants: Mapping[str, str]) -> str:
    """Return a stable full-SHA-256 identity for canonical feature/variant selections."""
    selection = Selection(
        features=tuple(sorted(features)), variants=tuple(sorted(variants.items()))
    )
    payload = compact_json_bytes(selection.as_json())
    digest = hashlib.sha256(b"d0.configuration/v1\0" + payload).hexdigest()
    return f"cfg-{digest}"


def _validate_check_fields(pack: str, name: str, value: JsonObject) -> None:
    common = {"kind", "required", "requires_feature"}
    specific = {
        "generation": set(),
        "source_hash": set(),
        "double_generation": set(),
        "fixture": set(),
        "pruning": {"assertions"},
        "golden": {"path", "expected"},
        "subprocess": {"command", "phase"},
    }
    kind = cast(str, value["kind"])
    expected = common | specific[kind]
    if kind == "subprocess":
        expected |= set(value) & {"live", "timeout_seconds"}
    if set(value) != expected:
        raise ContractError(
            f"check fields for {pack}/{name} must be exactly {sorted(expected)} for {kind}"
            + (" with optional live" if kind == "subprocess" else "")
        )


def _validate_check_paths(check: CheckDefinition) -> None:
    paths = [assertion.path for assertion in check.assertions]
    if check.path is not None:
        paths.append(check.path)
    for value in paths:
        try:
            validate_relative_path(value)
        except ValueError as error:
            raise ContractError(f"unsafe path in {check.ref}: {value}") from error
