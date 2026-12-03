# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

import copy
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
from conftest import REVISION

from d0.acceptance.canonical import JsonObject, read_json, sha256_file, write_json
from d0.acceptance.matrix import ExpectedMatrix
from d0.acceptance.results import AggregationError, aggregate_results, write_summary


def mutate(path: Path, operation: Callable[[JsonObject], None]) -> None:
    document = read_json(path)
    operation(document)
    write_json(path, document)


def set_status(document: JsonObject, check_id: str, status: str) -> None:
    checks = cast(list[JsonObject], document["checks"])
    check = next(value for value in checks if value["id"] == check_id)
    check["status"] = status
    check["reason"] = None if status == "PASS" else f"deliberate {status}"
    attempts = cast(list[JsonObject], check["attempts"])
    attempts[-1]["outcome"] = status
    attempts[-1]["message"] = check["reason"]


def reject(
    matrix: ExpectedMatrix,
    paths: list[Path],
    output: Path,
    match: str,
    revision: str = REVISION,
) -> None:
    with pytest.raises(AggregationError, match=match):
        aggregate_results(matrix, paths, revision, output)


def test_exact_successful_aggregation(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]], tmp_path: Path
) -> None:
    output, paths = successful_results
    summary = aggregate_results(matrix, paths, REVISION, output)
    assert summary["status"] == "PASS"
    assert summary["configuration_count"] == 3
    assert summary["check_count"] == 21
    configurations = cast(list[JsonObject], summary["configurations"])
    assert sum(cast(int, configuration["inapplicable"]) for configuration in configurations) == 3
    destination = tmp_path / "summary.json"
    write_summary(destination, summary)
    assert read_json(destination) == summary


def test_missing_configuration_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    reject(matrix, paths[1:], output, "missing configuration evidence")


def test_duplicate_configuration_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    duplicate = output / "results" / "duplicate.json"
    shutil.copy2(paths[0], duplicate)
    reject(matrix, [*paths, duplicate], output, "duplicate configuration evidence")


def test_stale_matrix_evidence_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(paths[0], lambda document: document.__setitem__("matrix_sha256", "0" * 64))
    reject(matrix, paths, output, "stale matrix evidence")


def test_wrong_source_revision_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    reject(matrix, paths, output, "wrong source revision", revision="b" * 40)


def test_extra_configuration_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    extra = output / "results" / "extra.json"
    shutil.copy2(paths[0], extra)
    mutate(extra, lambda document: document.__setitem__("configuration_id", "cfg-" + "f" * 64))
    reject(matrix, [*paths, extra], output, "extra configuration evidence")


def test_fail_is_never_aggregated(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(paths[0], lambda document: set_status(document, "fixture-core/generation", "FAIL"))
    reject(matrix, paths, output, "FAIL evidence")


def test_required_not_run_is_never_aggregated(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(paths[0], lambda document: set_status(document, "fixture-core/generation", "NOT_RUN"))
    reject(matrix, paths, output, "required NOT_RUN evidence")


def test_quarantined_evidence_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def quarantine(document: JsonObject) -> None:
        cast(list[JsonObject], document["checks"])[0]["quarantined"] = True

    mutate(paths[0], quarantine)
    reject(matrix, paths, output, "quarantined evidence is forbidden")


def test_quarantine_status_is_not_even_schema_valid(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(
        paths[0], lambda document: set_status(document, "fixture-core/generation", "QUARANTINED")
    )
    reject(matrix, paths, output, "validation failed")


def test_retried_assertion_into_success_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def retry(document: JsonObject) -> None:
        checks = cast(list[JsonObject], document["checks"])
        generation = next(check for check in checks if check["id"] == "fixture-core/generation")
        generation["attempts"] = [
            {"number": 1, "outcome": "FAIL", "message": "flaky assertion"},
            {"number": 2, "outcome": "PASS", "message": None},
        ]

    mutate(paths[0], retry)
    reject(matrix, paths, output, "assertion retry or retried-into-success")


def test_bounded_infrastructure_history_is_allowed(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def retry(document: JsonObject) -> None:
        checks = cast(list[JsonObject], document["checks"])
        generation = next(check for check in checks if check["id"] == "fixture-core/generation")
        generation["attempts"] = [
            {"number": 1, "outcome": "INFRASTRUCTURE_FAILURE", "message": "daemon unavailable"},
            {"number": 2, "outcome": "PASS", "message": None},
        ]

    mutate(paths[0], retry)
    assert aggregate_results(matrix, paths, REVISION, output)["status"] == "PASS"


def test_unbounded_infrastructure_history_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def retry(document: JsonObject) -> None:
        checks = cast(list[JsonObject], document["checks"])
        generation = next(check for check in checks if check["id"] == "fixture-core/generation")
        generation["attempts"] = [
            *[
                {
                    "number": number,
                    "outcome": "INFRASTRUCTURE_FAILURE",
                    "message": "daemon unavailable",
                }
                for number in range(1, 4)
            ],
            {"number": 4, "outcome": "PASS", "message": None},
        ]

    mutate(paths[0], retry)
    reject(matrix, paths, output, "more than three attempts")


def test_pruned_check_cannot_be_passed_or_omitted(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def pass_pruned(document: JsonObject) -> None:
        check = next(
            value
            for value in cast(list[JsonObject], document["checks"])
            if value["status"] == "INAPPLICABLE"
        )
        check["status"] = "PASS"
        check["reason"] = None
        cast(list[JsonObject], check["attempts"])[0].update({"outcome": "PASS", "message": None})

    mutate(paths[0], pass_pruned)
    reject(matrix, paths, output, "pruned check must be INAPPLICABLE")


def test_applicable_check_cannot_be_inapplicable(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(
        paths[0],
        lambda document: set_status(document, "fixture-core/generation", "INAPPLICABLE"),
    )
    reject(matrix, paths, output, "applicable check cannot be INAPPLICABLE")


def test_missing_extra_and_duplicate_checks_are_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(paths[0], lambda document: cast(list[JsonObject], document["checks"]).pop())
    reject(matrix, paths, output, "missing check evidence")

    output, paths = successful_results
    mutate(
        paths[0],
        lambda document: cast(list[JsonObject], document["checks"]).append(
            copy.deepcopy(cast(list[JsonObject], document["checks"])[0])
        ),
    )
    reject(matrix, paths, output, "duplicate check evidence")

    output, paths = successful_results

    def extra_check(document: JsonObject) -> None:
        check = copy.deepcopy(cast(list[JsonObject], document["checks"])[0])
        check["id"] = "fixture-api/extra"
        cast(list[JsonObject], document["checks"]).append(check)

    mutate(paths[0], extra_check)
    reject(matrix, paths, output, "extra check evidence")


def test_required_flag_and_attempt_sequence_must_match(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def mismatch(document: JsonObject) -> None:
        check = cast(list[JsonObject], document["checks"])[0]
        check["required"] = False
        cast(list[JsonObject], check["attempts"])[0]["number"] = 2

    mutate(paths[0], mismatch)
    with pytest.raises(AggregationError) as error:
        aggregate_results(matrix, paths, REVISION, output)
    assert "required flag mismatch" in str(error.value)
    assert "non-sequential attempt numbers" in str(error.value)


def test_final_attempt_must_match_status(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results

    def mismatch(document: JsonObject) -> None:
        check = cast(list[JsonObject], document["checks"])[0]
        cast(list[JsonObject], check["attempts"])[0]["outcome"] = "FAIL"

    mutate(paths[0], mismatch)
    reject(matrix, paths, output, "final attempt does not match status")


def test_artifacts_are_hashed_and_required(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    artifact = output / "artifacts" / "proof.log"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text("evidence\n", encoding="utf-8")

    def attach(document: JsonObject) -> None:
        cast(list[JsonObject], document["checks"])[0]["artifacts"] = [
            {"path": "artifacts/proof.log", "sha256": sha256_file(artifact)}
        ]

    mutate(paths[0], attach)
    assert aggregate_results(matrix, paths, REVISION, output)["status"] == "PASS"
    artifact.write_text("tampered\n", encoding="utf-8")
    reject(matrix, paths, output, "artifact hash mismatch")
    artifact.unlink()
    reject(matrix, paths, output, "missing artifact")


def test_artifact_symlink_escape_is_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]], tmp_path: Path
) -> None:
    output, paths = successful_results
    outside = tmp_path / "outside.log"
    outside.write_text("outside evidence\n", encoding="utf-8")
    link = output / "artifacts" / "escape.log"
    link.symlink_to(outside)

    def attach(document: JsonObject) -> None:
        cast(list[JsonObject], document["checks"])[0]["artifacts"] = [
            {"path": "artifacts/escape.log", "sha256": sha256_file(outside)}
        ]

    mutate(paths[0], attach)
    reject(matrix, paths, output, "artifact escapes evidence root")


def test_unknown_result_fields_are_rejected(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    mutate(paths[0], lambda document: document.__setitem__("ci_provider", "github"))
    reject(matrix, paths, output, "Additional properties")
