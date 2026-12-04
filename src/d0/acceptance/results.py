# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Exact per-configuration evidence and fail-closed matrix aggregation."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import cast

from d0.acceptance.canonical import (
    ContractError,
    JsonObject,
    read_json,
    sha256_file,
    write_json,
)
from d0.acceptance.matrix import CheckDefinition, Configuration, ExpectedMatrix
from d0.acceptance.schema import validate_schema
from d0.paths import validate_relative_path

RESULT_SCHEMA = "result-v1.schema.json"
SUMMARY_SCHEMA = "summary-v1.schema.json"


class AggregationError(ValueError):
    """One or more evidence files prevent exact release aggregation."""

    def __init__(self, errors: list[str]):
        self.errors = tuple(sorted(set(errors)))
        super().__init__("acceptance aggregation rejected evidence:\n- " + "\n- ".join(self.errors))


@dataclass(frozen=True)
class Attempt:
    number: int
    outcome: str
    message: str | None = None

    def as_json(self) -> JsonObject:
        return {"number": self.number, "outcome": self.outcome, "message": self.message}


@dataclass(frozen=True)
class Artifact:
    path: str
    sha256: str

    def as_json(self) -> JsonObject:
        return {"path": self.path, "sha256": self.sha256}


def _valid_theme_measurement(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if any(type(value.get(key)) is not int for key in ("rules", "bytes", "gzipBytes")):
        return False
    digest = value.get("sha256")
    return (
        value["rules"] >= 1
        and value["bytes"] >= 0
        and value["gzipBytes"] >= 0
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
    )


def _valid_locale_totals(value: object) -> bool:
    return isinstance(value, dict) and all(
        type(value.get(key)) is int and value[key] >= 0
        for key in ("totalBytes", "totalGzipBytes", "baselineBytes", "baselineGzipBytes")
    )


def assert_frontend_evidence(name: str, path: Path) -> None:
    """Require clean, attributable production-browser JSON at execution and aggregation."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AssertionError(f"invalid live browser evidence {name}: {error}") from error
    if name.startswith("browser-"):
        stats = document.get("stats") if isinstance(document, dict) else None
        if not isinstance(stats, dict) or any(
            type(stats.get(key)) is not int
            for key in ("expected", "unexpected", "flaky", "skipped")
        ):
            raise AssertionError(f"Playwright stats are missing from {name}")
        if (
            stats["expected"] < 1
            or stats["unexpected"] != 0
            or stats["flaky"] != 0
            or stats["skipped"] != 0
        ):
            raise AssertionError(f"Playwright did not record a clean PASS in {name}")
        return

    details = document if isinstance(document, dict) else {}
    theme = details.get("theme")
    locales = details.get("locales")
    totals = details.get("localeTotals")
    theme_totals = theme.get("localeTotals") if isinstance(theme, dict) else None
    keys = ("totalBytes", "totalGzipBytes", "baselineBytes", "baselineGzipBytes")
    if (
        any(type(details.get(key)) is not int or details[key] < 1 for key in keys)
        or not isinstance(locales, list)
        or not locales
        or any(not isinstance(locale, str) or not locale for locale in locales)
        or len(set(locales)) != len(locales)
        or not isinstance(theme, dict)
        or not isinstance(theme.get("enabled"), bool)
        or not _valid_theme_measurement(theme.get("light"))
        or not _valid_theme_measurement(theme.get("dark"))
        or not isinstance(totals, dict)
        or set(totals) != set(locales)
        or not isinstance(theme_totals, dict)
        or set(theme_totals) != set(locales)
    ):
        raise AssertionError("frontend-build.json lacks complete size and theme evidence")
    for locale in locales:
        locale_theme = theme_totals[locale]
        if (
            not _valid_locale_totals(totals[locale])
            or not isinstance(locale_theme, dict)
            or not _valid_theme_measurement(locale_theme.get("light"))
            or not _valid_theme_measurement(locale_theme.get("dark"))
        ):
            raise AssertionError(f"frontend-build.json lacks complete {locale} evidence")
    if any(details[key] != sum(totals[locale][key] for locale in locales) for key in keys):
        raise AssertionError("frontend-build.json global and per-locale totals differ")


@dataclass(frozen=True)
class CheckEvidence:
    id: str
    required: bool
    status: str
    reason: str | None = None
    quarantined: bool = False
    attempts: tuple[Attempt, ...] = field(default_factory=tuple)
    artifacts: tuple[Artifact, ...] = ()

    def __post_init__(self) -> None:
        if not self.attempts:
            object.__setattr__(
                self,
                "attempts",
                (Attempt(number=1, outcome=self.status, message=self.reason),),
            )

    @classmethod
    def single(
        cls,
        ref: str,
        required: bool,
        status: str,
        reason: str | None = None,
        artifacts: tuple[Artifact, ...] = (),
    ) -> CheckEvidence:
        return cls(
            id=ref,
            required=required,
            status=status,
            reason=reason,
            attempts=(Attempt(number=1, outcome=status, message=reason),),
            artifacts=artifacts,
        )

    def as_json(self) -> JsonObject:
        return {
            "id": self.id,
            "required": self.required,
            "status": self.status,
            "reason": self.reason,
            "quarantined": self.quarantined,
            "attempts": [attempt.as_json() for attempt in self.attempts],
            "artifacts": [artifact.as_json() for artifact in self.artifacts],
        }


@dataclass(frozen=True)
class ConfigurationResult:
    configuration_id: str
    matrix_sha256: str
    source_revision: str
    checks: tuple[CheckEvidence, ...]

    def as_json(self) -> JsonObject:
        return {
            "schema_version": "d0.acceptance-result/v1",
            "configuration_id": self.configuration_id,
            "matrix_sha256": self.matrix_sha256,
            "source_revision": self.source_revision,
            "checks": [check.as_json() for check in self.checks],
        }


def result_for(
    matrix: ExpectedMatrix,
    configuration: Configuration,
    source_revision: str,
    checks: tuple[CheckEvidence, ...],
) -> ConfigurationResult:
    return ConfigurationResult(
        configuration_id=configuration.id,
        matrix_sha256=matrix.digest,
        source_revision=source_revision,
        checks=checks,
    )


def write_result(path: Path, result: ConfigurationResult) -> None:
    document = result.as_json()
    validate_schema(document, RESULT_SCHEMA)
    write_json(path, document)


def load_result(path: Path) -> ConfigurationResult:
    document = read_json(path)
    validate_schema(document, RESULT_SCHEMA)
    checks: list[CheckEvidence] = []
    for value in cast(list[JsonObject], document["checks"]):
        attempts = tuple(
            Attempt(
                number=cast(int, attempt["number"]),
                outcome=cast(str, attempt["outcome"]),
                message=cast(str | None, attempt["message"]),
            )
            for attempt in cast(list[JsonObject], value["attempts"])
        )
        artifacts = tuple(
            Artifact(path=cast(str, artifact["path"]), sha256=cast(str, artifact["sha256"]))
            for artifact in cast(list[JsonObject], value["artifacts"])
        )
        checks.append(
            CheckEvidence(
                id=cast(str, value["id"]),
                required=cast(bool, value["required"]),
                status=cast(str, value["status"]),
                reason=cast(str | None, value["reason"]),
                quarantined=cast(bool, value["quarantined"]),
                attempts=attempts,
                artifacts=artifacts,
            )
        )
    return ConfigurationResult(
        configuration_id=cast(str, document["configuration_id"]),
        matrix_sha256=cast(str, document["matrix_sha256"]),
        source_revision=cast(str, document["source_revision"]),
        checks=tuple(checks),
    )


def aggregate_results(
    matrix: ExpectedMatrix,
    result_paths: list[Path],
    source_revision: str,
    artifact_root: Path | None = None,
    live: bool = False,
) -> JsonObject:
    """Accept exactly one complete, current, successful result per configuration."""
    errors: list[str] = []
    loaded: list[tuple[Path, ConfigurationResult]] = []
    for path in sorted(result_paths):
        try:
            loaded.append((path, load_result(path)))
        except (ContractError, OSError) as error:
            errors.append(f"{path}: {error}")

    by_id: dict[str, list[tuple[Path, ConfigurationResult]]] = {}
    for path, result in loaded:
        by_id.setdefault(result.configuration_id, []).append((path, result))

    expected_ids = {configuration.id for configuration in matrix.configurations}
    for configuration_id_value in sorted(set(by_id) - expected_ids):
        errors.append(f"extra configuration evidence: {configuration_id_value}")
    for configuration_id_value in sorted(expected_ids - set(by_id)):
        errors.append(f"missing configuration evidence: {configuration_id_value}")

    summaries: list[JsonObject] = []
    check_count = 0
    for configuration in matrix.configurations:
        candidates = by_id.get(configuration.id, [])
        if len(candidates) > 1:
            paths = ", ".join(str(path) for path, _ in candidates)
            errors.append(f"duplicate configuration evidence for {configuration.id}: {paths}")
            continue
        if len(candidates) != 1:
            continue
        path, result = candidates[0]
        prefix = f"{configuration.id} ({path})"
        if result.matrix_sha256 != matrix.digest:
            errors.append(f"stale matrix evidence for {prefix}: {result.matrix_sha256}")
        if result.source_revision != source_revision:
            errors.append(
                f"wrong source revision for {prefix}: "
                f"expected {source_revision}, got {result.source_revision}"
            )
        expected_checks = {ref: matrix.checks[ref] for ref in configuration.checks}
        actual_checks: dict[str, CheckEvidence] = {}
        for check in result.checks:
            if check.id in actual_checks:
                errors.append(f"duplicate check evidence for {prefix}: {check.id}")
            actual_checks[check.id] = check
        for ref in sorted(set(expected_checks) - set(actual_checks)):
            errors.append(f"missing check evidence for {prefix}: {ref}")
        for ref in sorted(set(actual_checks) - set(expected_checks)):
            errors.append(f"extra check evidence for {prefix}: {ref}")

        passed = 0
        inapplicable = 0
        for ref, definition in expected_checks.items():
            evidence = actual_checks.get(ref)
            if evidence is None:
                continue
            check_prefix = f"{prefix}: {ref}"
            applicable = definition.applicable(configuration.selection)
            expected_required = definition.required_for(applicable=applicable, live=live)
            if evidence.required != expected_required:
                errors.append(f"required flag mismatch for {check_prefix}")
            if evidence.quarantined:
                errors.append(f"quarantined evidence is forbidden for {check_prefix}")
            if evidence.status == "FAIL":
                errors.append(f"FAIL evidence for {check_prefix}; inspect redacted artifacts")
            if expected_required and evidence.status == "NOT_RUN":
                errors.append(f"required NOT_RUN evidence for {check_prefix}")
            if evidence.status == "PASS" and evidence.reason is not None:
                errors.append(f"PASS evidence must not have a reason for {check_prefix}")
            if evidence.status != "PASS" and not evidence.reason:
                errors.append(f"non-PASS evidence needs a reason for {check_prefix}")

            if not applicable and evidence.status != "INAPPLICABLE":
                errors.append(
                    f"pruned check must be INAPPLICABLE for {check_prefix}, got {evidence.status}"
                )
            if applicable and evidence.status == "INAPPLICABLE":
                errors.append(f"applicable check cannot be INAPPLICABLE for {check_prefix}")
            if evidence.status == "PASS":
                passed += 1
            elif evidence.status == "INAPPLICABLE":
                inapplicable += 1

            if len(evidence.attempts) > 3:
                errors.append(f"more than three attempts for {check_prefix}")
            expected_numbers = list(range(1, len(evidence.attempts) + 1))
            actual_numbers = [attempt.number for attempt in evidence.attempts]
            if actual_numbers != expected_numbers:
                errors.append(f"non-sequential attempt numbers for {check_prefix}")
            if evidence.attempts[-1].outcome != evidence.status:
                errors.append(f"final attempt does not match status for {check_prefix}")
            if any(
                attempt.outcome != "INFRASTRUCTURE_FAILURE" for attempt in evidence.attempts[:-1]
            ):
                errors.append(
                    f"assertion retry or retried-into-success evidence for {check_prefix}"
                )
            _validate_artifacts(
                evidence,
                definition,
                check_prefix,
                configuration.id,
                artifact_root,
                errors,
            )
        summaries.append(
            {
                "id": configuration.id,
                "status": "PASS",
                "passed": passed,
                "inapplicable": inapplicable,
            }
        )
        check_count += len(result.checks)

    if errors:
        raise AggregationError(errors)
    summary: JsonObject = {
        "schema_version": "d0.acceptance-summary/v1",
        "matrix_id": matrix.matrix_id,
        "matrix_sha256": matrix.digest,
        "source_revision": source_revision,
        "status": "PASS",
        "configuration_count": len(matrix.configurations),
        "check_count": check_count,
        "configurations": summaries,
    }
    validate_schema(summary, SUMMARY_SCHEMA)
    return summary


def write_summary(path: Path, summary: JsonObject) -> None:
    validate_schema(summary, SUMMARY_SCHEMA)
    write_json(path, summary)


def _validate_artifacts(
    evidence: CheckEvidence,
    definition: CheckDefinition,
    prefix: str,
    configuration_id: str,
    artifact_root: Path | None,
    errors: list[str],
) -> None:
    if (
        definition.kind == "subprocess"
        and evidence.status in {"PASS", "FAIL"}
        and not evidence.artifacts
    ):
        errors.append(f"subprocess evidence has no captured log for {prefix}")
    browser_artifacts: dict[str, str] = {}
    if definition.requires_browser_evidence and evidence.status == "PASS":
        artifact_paths = {artifact.path for artifact in evidence.artifacts}
        for name in (
            "browser-chromium.json",
            "browser-firefox.json",
            "browser-webkit.json",
            "frontend-build.json",
        ):
            expected_path = f"artifacts/{configuration_id}/{name}"
            browser_artifacts[expected_path] = name
            if expected_path not in artifact_paths:
                errors.append(f"live browser evidence is missing {name} for {prefix}")
    seen: set[str] = set()
    for artifact in evidence.artifacts:
        try:
            validate_relative_path(artifact.path)
        except ValueError:
            errors.append(f"unsafe artifact path for {prefix}: {artifact.path}")
            continue
        if browser_artifacts and not artifact.path.startswith(f"artifacts/{configuration_id}/"):
            errors.append(
                f"browser evidence escapes owning configuration for {prefix}: {artifact.path}"
            )
        if artifact.path in seen:
            errors.append(f"duplicate artifact path for {prefix}: {artifact.path}")
            continue
        seen.add(artifact.path)
        if artifact_root is None:
            continue
        path = PurePosixPath(artifact.path)
        try:
            local_path = artifact_root.resolve().joinpath(*path.parts)
            resolved_path = local_path.resolve()
            contained = resolved_path.is_relative_to(artifact_root.resolve())
        except OSError as error:
            errors.append(f"cannot resolve artifact for {prefix}: {artifact.path}: {error}")
            continue
        if not contained:
            errors.append(f"artifact escapes evidence root for {prefix}: {artifact.path}")
        elif browser_artifacts and resolved_path != local_path:
            errors.append(f"browser evidence contains a symlink for {prefix}: {artifact.path}")
        elif not local_path.is_file():
            errors.append(f"missing artifact for {prefix}: {artifact.path}")
        else:
            try:
                matches = sha256_file(local_path) == artifact.sha256
            except OSError as error:
                errors.append(f"cannot hash artifact for {prefix}: {artifact.path}: {error}")
            else:
                if not matches:
                    errors.append(f"artifact hash mismatch for {prefix}: {artifact.path}")
                elif artifact.path in browser_artifacts:
                    try:
                        assert_frontend_evidence(browser_artifacts[artifact.path], local_path)
                    except AssertionError as error:
                        errors.append(f"invalid aggregated browser evidence for {prefix}: {error}")
