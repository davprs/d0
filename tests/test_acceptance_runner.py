# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

import copy
import os
import sys
from pathlib import Path
from typing import cast

import pytest
from conftest import MANIFEST, REVISION

from d0.acceptance.canonical import JsonObject, read_json, sha256_file, write_json
from d0.acceptance.cli import main
from d0.acceptance.fixtures import FixtureAdapter
from d0.acceptance.matrix import ExpectedMatrix, PruningAssertion, Selection
from d0.acceptance.orchestration import SubprocessAssertionError, SubprocessOrchestrator
from d0.acceptance.redaction import Redactor
from d0.acceptance.results import AggregationError, aggregate_results
from d0.acceptance.runner import ConfigurationRunner, GenerationOutcome
from d0.acceptance.source import (
    assert_golden,
    assert_pruning,
    assert_same_source,
    source_tree_hash,
)


def test_fixture_configurations_prove_pruned_checks_are_inapplicable(
    matrix: ExpectedMatrix, tmp_path: Path
) -> None:
    outcomes = [
        ConfigurationRunner(matrix, configuration, REVISION, FixtureAdapter(), tmp_path).run()
        for configuration in matrix.configurations
    ]
    assert [outcome.result.checks for outcome in outcomes]
    inapplicable = [
        (configuration.id, check.id)
        for configuration, outcome in zip(matrix.configurations, outcomes, strict=True)
        for check in outcome.result.checks
        if check.status == "INAPPLICABLE"
    ]
    assert len(inapplicable) == 3
    assert all(check.status != "FAIL" for outcome in outcomes for check in outcome.result.checks)
    summary = aggregate_results(
        matrix, [outcome.result_path for outcome in outcomes], REVISION, tmp_path
    )
    assert summary["status"] == "PASS"


def test_positive_and_negative_pruning_assertions(tmp_path: Path) -> None:
    (tmp_path / "retained").write_text("yes", encoding="utf-8")
    assert_pruning(
        tmp_path,
        (
            PruningAssertion("retained", True),
            PruningAssertion("removed", False),
        ),
    )
    (tmp_path / "removed").write_text("unexpected", encoding="utf-8")
    with pytest.raises(AssertionError, match="removed must be pruned"):
        assert_pruning(tmp_path, (PruningAssertion("removed", False),))
    with pytest.raises(AssertionError, match="retained must be retained"):
        assert_pruning(tmp_path / "missing", (PruningAssertion("retained", True),))


def test_targeted_golden_helper_is_exact(tmp_path: Path) -> None:
    (tmp_path / "golden.txt").write_text("line\n", encoding="utf-8")
    assert_golden(tmp_path, "golden.txt", "line\n")
    with pytest.raises(AssertionError, match="golden mismatch"):
        assert_golden(tmp_path, "golden.txt", "line")
    with pytest.raises(AssertionError, match="unsafe relative path"):
        assert_golden(tmp_path, "../secret", "never read")
    root = tmp_path / "source"
    root.mkdir()
    (tmp_path / "secret").write_text("do not disclose", encoding="utf-8")
    (root / "escape").symlink_to(tmp_path / "secret")
    with pytest.raises(AssertionError, match="escapes generated source"):
        assert_golden(root, "escape", "never read")


def test_source_hash_is_repeatable_and_detects_content_and_mode(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("first", encoding="utf-8")
    initial = source_tree_hash(tmp_path)
    assert source_tree_hash(tmp_path) == initial
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "ephemeral").write_text("ignored", encoding="utf-8")
    assert source_tree_hash(tmp_path) == initial
    source.write_text("second", encoding="utf-8")
    changed = source_tree_hash(tmp_path)
    assert changed != initial
    source.chmod(0o755)
    assert source_tree_hash(tmp_path) != changed


def test_double_generation_comparison_detects_tree_drift(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    (first / "same").write_text("content", encoding="utf-8")
    (second / "same").write_text("content", encoding="utf-8")
    assert_same_source(first, second)
    (second / "extra").write_text("drift", encoding="utf-8")
    with pytest.raises(AssertionError, match="double generation differs"):
        assert_same_source(first, second)


class DriftingAdapter:
    def __init__(self) -> None:
        self.calls = 0
        self.fixture = FixtureAdapter()

    def generate(self, selection: Selection, destination: Path) -> GenerationOutcome:
        self.calls += 1
        outcome = self.fixture.generate(selection, destination)
        if self.calls > 1:
            (destination / "drift.txt").write_text("not deterministic", encoding="utf-8")
            return GenerationOutcome(source_hash=source_tree_hash(destination))
        return outcome


def test_double_generation_failure_is_not_retried(matrix: ExpectedMatrix, tmp_path: Path) -> None:
    adapter = DriftingAdapter()
    outcome = ConfigurationRunner(
        matrix, matrix.configurations[0], REVISION, adapter, tmp_path
    ).run()
    double = next(
        check for check in outcome.result.checks if check.id == "fixture-core/double-generation"
    )
    assert double.status == "FAIL"
    assert len(double.attempts) == 1
    assert adapter.calls == 2


class FailingGenerationAdapter:
    def __init__(self, secret: str = "") -> None:
        self.calls = 0
        self.secret = secret

    def generate(self, selection: Selection, destination: Path) -> GenerationOutcome:
        self.calls += 1
        raise AssertionError(f"generation failed with token={self.secret}")


def test_generation_failure_marks_dependents_not_run_without_retry(
    matrix: ExpectedMatrix, tmp_path: Path
) -> None:
    adapter = FailingGenerationAdapter("s3cr3t")
    outcome = ConfigurationRunner(
        matrix,
        matrix.configurations[0],
        REVISION,
        adapter,
        tmp_path,
        redactor=Redactor(("s3cr3t",)),
    ).run()
    assert adapter.calls == 1
    generation = next(
        check for check in outcome.result.checks if check.id == "fixture-core/generation"
    )
    assert generation.status == "FAIL"
    assert generation.reason is not None and "s3cr3t" not in generation.reason
    assert any(check.status == "NOT_RUN" for check in outcome.result.checks)
    assert all(len(check.attempts) == 1 for check in outcome.result.checks)
    assert "s3cr3t" not in outcome.result_path.read_text(encoding="utf-8")


def test_runner_connects_declarative_api_checks_to_subprocess_interface(
    matrix: ExpectedMatrix, tmp_path: Path
) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    api_pack = cast(JsonObject, packs["fixture-api"])
    checks = cast(dict[str, JsonObject], api_pack["checks"])
    checks["api-smoke"].update(
        {
            "kind": "subprocess",
            "command": [
                sys.executable,
                "-c",
                "import os; print(os.environ['D0_CHECK_ID'], os.environ['D0_CHECK_PHASE'])",
            ],
            "phase": "api",
        }
    )
    subprocess_matrix = ExpectedMatrix.from_json(raw)
    configuration = next(
        value
        for value in subprocess_matrix.configurations
        if value.selection.features == ("fixture-api",)
    )
    outcome = ConfigurationRunner(
        subprocess_matrix, configuration, REVISION, FixtureAdapter(), tmp_path
    ).run()
    api = next(check for check in outcome.result.checks if check.id == "fixture-api/api-smoke")
    assert api.status == "PASS"
    assert len(api.artifacts) == 1
    log = tmp_path.joinpath(*Path(api.artifacts[0].path).parts).read_text(encoding="utf-8")
    assert "fixture-api/api-smoke api" in log

    paths = [outcome.result_path]
    for other in subprocess_matrix.configurations:
        if other.id != configuration.id:
            paths.append(
                ConfigurationRunner(subprocess_matrix, other, REVISION, FixtureAdapter(), tmp_path)
                .run()
                .result_path
            )
    document = read_json(outcome.result_path)
    api_document = next(
        value
        for value in cast(list[JsonObject], document["checks"])
        if value["id"] == "fixture-api/api-smoke"
    )
    api_document["artifacts"] = []
    write_json(outcome.result_path, document)
    with pytest.raises(AggregationError, match="subprocess evidence has no captured log"):
        aggregate_results(subprocess_matrix, paths, REVISION, tmp_path)


def test_core_live_checks_are_optional_offline_and_required_without_frontend_json(
    matrix: ExpectedMatrix, tmp_path: Path
) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    check: JsonObject = {
        "kind": "subprocess",
        "command": [sys.executable, "-c", "print('real core live assertion passed')"],
        "phase": "browser",
        "live": True,
        "required": False,
        "requires_feature": "fixture-api",
        "timeout_seconds": 17,
    }
    packs["core"] = {"checks": {"live-compose": check, "live-kubernetes": copy.deepcopy(check)}}
    live_refs = ("core/live-compose", "core/live-kubernetes")
    for value in cast(list[JsonObject], raw["configurations"]):
        checks = cast(list[str], value["checks"])
        checks.remove("fixture-api/api-smoke")
        checks.extend(live_refs)
        value["expected_check_count"] = len(checks)
    live_matrix = ExpectedMatrix.from_json(raw)
    assert live_matrix.checks["core/live-compose"].timeout_seconds == 17

    offline_paths = []
    for configuration in live_matrix.configurations:
        outcome = ConfigurationRunner(
            live_matrix, configuration, REVISION, FixtureAdapter(), tmp_path / "offline"
        ).run()
        offline_paths.append(outcome.result_path)
        if "fixture-api" in configuration.selection.features:
            for ref in live_refs:
                evidence = next(item for item in outcome.result.checks if item.id == ref)
                assert evidence.status == "NOT_RUN"
                assert not evidence.required
                assert evidence.reason is not None and "LIVE=1" in evidence.reason
    aggregate_results(live_matrix, offline_paths, REVISION, tmp_path / "offline")

    live_paths = []
    for configuration in live_matrix.configurations:
        outcome = ConfigurationRunner(
            live_matrix,
            configuration,
            REVISION,
            FixtureAdapter(),
            tmp_path / "live",
            live=True,
        ).run()
        live_paths.append(outcome.result_path)
        if "fixture-api" in configuration.selection.features:
            for ref in live_refs:
                evidence = next(item for item in outcome.result.checks if item.id == ref)
                assert evidence.status == "PASS"
                assert evidence.required
                assert [artifact.path.rsplit("/", 1)[-1] for artifact in evidence.artifacts] == [
                    f"{ref.replace('/', '-')}.log"
                ]
    aggregate_results(live_matrix, live_paths, REVISION, tmp_path / "live", live=True)
    with pytest.raises(AggregationError) as error:
        aggregate_results(live_matrix, offline_paths, REVISION, tmp_path / "offline", live=True)
    assert "required flag mismatch" in str(error.value)
    assert "required NOT_RUN evidence" in str(error.value)


def test_production_browser_requires_and_retains_clean_per_engine_json(
    matrix: ExpectedMatrix, tmp_path: Path
) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    check: JsonObject = {
        "kind": "subprocess",
        "phase": "browser",
        "live": True,
        "required": True,
        "requires_feature": "fixture-api",
    }
    packs["angular"] = {"checks": {"production-browser": check}}
    configurations = cast(list[JsonObject], raw["configurations"])
    selected = next(
        value
        for value in configurations
        if set(cast(list[str], value["features"])) == {"fixture-api", "fixture-browser"}
    )
    cast(list[str], selected["checks"]).append("angular/production-browser")
    selected["expected_check_count"] = cast(int, selected["expected_check_count"]) + 1
    raw["configurations"] = [selected]
    raw["expected_configuration_count"] = 1
    create_evidence = (
        "import json,os,pathlib; p=pathlib.Path(os.environ['D0_ARTIFACT_DIR']); "
        "stats={'expected':1,'unexpected':0,'flaky':0,'skipped':0}; "
        "[(p/f'browser-{e}.json').write_text(json.dumps({'stats':stats})) "
        "for e in ('chromium','firefox','webkit')]; "
        "measurement={'rules':1,'bytes':0,'gzipBytes':0,'sha256':'0'*64}; "
        "theme={'enabled':False,'light':measurement,'dark':measurement,"
        "'localeTotals':{'en':{'light':measurement,'dark':measurement}}}; "
        "totals={'totalBytes':1,'totalGzipBytes':1,'baselineBytes':1,"
        "'baselineGzipBytes':1}; "
        "(p/'frontend-build.json').write_text(json.dumps({**totals,'theme':theme,"
        "'locales':['en'],'localeTotals':{'en':totals}}))"
    )
    check["command"] = [sys.executable, "-c", create_evidence]
    live_matrix = ExpectedMatrix.from_json(raw)
    configuration = live_matrix.configurations[0]
    outcome = ConfigurationRunner(
        live_matrix,
        configuration,
        REVISION,
        FixtureAdapter(),
        tmp_path / "complete",
        live=True,
    ).run()
    evidence = next(
        item for item in outcome.result.checks if item.id == "angular/production-browser"
    )
    assert evidence.status == "PASS"
    assert {artifact.path.rsplit("/", 1)[-1] for artifact in evidence.artifacts} == {
        "angular-production-browser.log",
        "browser-chromium.json",
        "browser-firefox.json",
        "browser-webkit.json",
        "frontend-build.json",
    }
    aggregate_results(
        live_matrix, [outcome.result_path], REVISION, tmp_path / "complete", live=True
    )
    document = read_json(outcome.result_path)
    production = next(
        value
        for value in cast(list[JsonObject], document["checks"])
        if value["id"] == "angular/production-browser"
    )
    artifacts = cast(list[JsonObject], production["artifacts"])
    chromium = next(
        artifact
        for artifact in artifacts
        if cast(str, artifact["path"]).endswith("browser-chromium.json")
    )
    chromium_path = tmp_path / "complete" / cast(str, chromium["path"])
    original_chromium = chromium_path.read_bytes()
    original_sha256 = chromium["sha256"]
    foreign_path = tmp_path / "complete/artifacts/cfg-foreign/browser-chromium.json"
    foreign_path.parent.mkdir(parents=True)
    foreign_path.write_bytes(original_chromium)
    chromium["path"] = "artifacts/cfg-foreign/browser-chromium.json"
    write_json(outcome.result_path, document)
    with pytest.raises(AggregationError, match="browser evidence escapes owning configuration"):
        aggregate_results(
            live_matrix, [outcome.result_path], REVISION, tmp_path / "complete", live=True
        )

    chromium["path"] = f"artifacts/{configuration.id}/browser-chromium.json"
    chromium_path.unlink()
    chromium_path.symlink_to(foreign_path)
    write_json(outcome.result_path, document)
    with pytest.raises(AggregationError, match="browser evidence contains a symlink"):
        aggregate_results(
            live_matrix, [outcome.result_path], REVISION, tmp_path / "complete", live=True
        )

    chromium_path.unlink()
    chromium_path.write_bytes(original_chromium)
    write_json(
        chromium_path,
        {"stats": {"expected": 1, "unexpected": 1, "flaky": 0, "skipped": 0}},
    )
    chromium["sha256"] = sha256_file(chromium_path)
    write_json(outcome.result_path, document)
    with pytest.raises(AggregationError, match="invalid aggregated browser evidence"):
        aggregate_results(
            live_matrix, [outcome.result_path], REVISION, tmp_path / "complete", live=True
        )

    chromium_path.write_bytes(original_chromium)
    chromium["sha256"] = original_sha256
    build = next(
        artifact
        for artifact in artifacts
        if cast(str, artifact["path"]).endswith("frontend-build.json")
    )
    build_path = tmp_path / "complete" / cast(str, build["path"])
    original_build = read_json(build_path)
    for mutation, message in (
        ("totals", "complete size and theme evidence"),
        ("theme", "complete en evidence"),
        ("sum", "global and per-locale totals differ"),
    ):
        invalid_build = copy.deepcopy(original_build)
        if mutation == "totals":
            invalid_build.pop("localeTotals")
        elif mutation == "theme":
            locale_theme = cast(
                JsonObject,
                cast(JsonObject, cast(JsonObject, invalid_build["theme"])["localeTotals"])["en"],
            )
            locale_theme.pop("dark")
        else:
            invalid_build["totalBytes"] = 2
        write_json(build_path, invalid_build)
        build["sha256"] = sha256_file(build_path)
        write_json(outcome.result_path, document)
        with pytest.raises(AggregationError, match=message):
            aggregate_results(
                live_matrix, [outcome.result_path], REVISION, tmp_path / "complete", live=True
            )
    write_json(build_path, original_build)
    build["sha256"] = sha256_file(build_path)
    production["artifacts"] = [
        artifact
        for artifact in cast(list[JsonObject], production["artifacts"])
        if cast(str, artifact["path"]).endswith("angular-production-browser.log")
    ]
    write_json(outcome.result_path, document)
    with pytest.raises(AggregationError, match="live browser evidence is missing"):
        aggregate_results(
            live_matrix, [outcome.result_path], REVISION, tmp_path / "complete", live=True
        )

    check["command"] = [sys.executable, "-c", "print('no engine evidence')"]
    incomplete_matrix = ExpectedMatrix.from_json(raw)
    incomplete = ConfigurationRunner(
        incomplete_matrix,
        configuration,
        REVISION,
        FixtureAdapter(),
        tmp_path / "incomplete",
        live=True,
    ).run()
    evidence = next(
        item for item in incomplete.result.checks if item.id == "angular/production-browser"
    )
    assert evidence.status == "FAIL"
    assert evidence.reason is not None and "browser-chromium.json" in evidence.reason
    assert [artifact.path.rsplit("/", 1)[-1] for artifact in evidence.artifacts] == [
        "angular-production-browser.log"
    ]

    check["command"] = [
        sys.executable,
        "-c",
        create_evidence + "; (p/'browser-chromium.json').write_text('{')",
    ]
    invalid_matrix = ExpectedMatrix.from_json(raw)
    invalid = ConfigurationRunner(
        invalid_matrix,
        configuration,
        REVISION,
        FixtureAdapter(),
        tmp_path / "invalid",
        live=True,
    ).run()
    evidence = next(
        item for item in invalid.result.checks if item.id == "angular/production-browser"
    )
    assert evidence.status == "FAIL"
    assert evidence.reason is not None and "invalid live browser evidence" in evidence.reason
    assert {artifact.path.rsplit("/", 1)[-1] for artifact in evidence.artifacts} == {
        "angular-production-browser.log",
        "browser-chromium.json",
        "browser-firefox.json",
        "browser-webkit.json",
        "frontend-build.json",
    }

    check["command"] = [
        sys.executable,
        "-c",
        create_evidence.replace("'expected':1", "'expected':0"),
    ]
    unclean_matrix = ExpectedMatrix.from_json(raw)
    unclean = ConfigurationRunner(
        unclean_matrix,
        configuration,
        REVISION,
        FixtureAdapter(),
        tmp_path / "unclean",
        live=True,
    ).run()
    evidence = next(
        item for item in unclean.result.checks if item.id == "angular/production-browser"
    )
    assert evidence.status == "FAIL"
    assert evidence.reason is not None and "clean PASS" in evidence.reason


def test_subprocess_orchestration_redacts_and_hashes_success_log(tmp_path: Path) -> None:
    artifact = tmp_path / "browser.log"
    orchestrator = SubprocessOrchestrator(Redactor(("s3cr3t",)))
    evidence = orchestrator.run(
        [
            sys.executable,
            "-c",
            "import os; print('token=s3cr3t ' + os.environ['API_TOKEN'] + ' ' "
            "+ os.environ['D0_PHASE'])",
        ],
        cwd=tmp_path,
        artifact=artifact,
        artifact_name="artifacts/browser.log",
        environment={"API_TOKEN": "env-s3cr3t", "D0_PHASE": "browser"},
        timeout_seconds=10,
    )
    rendered = artifact.read_text(encoding="utf-8")
    assert "s3cr3t" not in rendered
    assert "env-s3cr3t" not in rendered
    assert "token=<redacted>" in rendered
    assert "browser" in rendered
    assert evidence.sha256 == sha256_file(artifact)


def test_redactor_covers_prefixed_and_complete_quoted_credentials() -> None:
    rendered = Redactor().text(
        "client_secret=inline db_password=dbpass github_token=ghp_secret "
        "password=\"s3cr3t with spaces\" private_key='private with spaces'"
    )
    for secret in (
        "inline",
        "dbpass",
        "ghp_secret",
        "s3cr3t with spaces",
        "private with spaces",
    ):
        assert secret not in rendered
    assert 'password="<redacted>"' in rendered
    assert "private_key='<redacted>'" in rendered


def test_redactor_covers_secret_and_private_keys() -> None:
    redactor = Redactor.from_environment({"SECRET_KEY": "env-secret", "PRIVATE_KEY": "env-private"})
    rendered = redactor.text(
        "SECRET_KEY=inline-secret PRIVATE_KEY=inline-private env-secret env-private"
    )
    assert "inline-secret" not in rendered
    assert "inline-private" not in rendered
    assert "env-secret" not in rendered
    assert "env-private" not in rendered


def test_subprocess_failure_preserves_attributable_log_and_does_not_retry(
    tmp_path: Path,
) -> None:
    artifact = tmp_path / "api.log"
    orchestrator = SubprocessOrchestrator(Redactor(("s3cr3t",)))
    with pytest.raises(SubprocessAssertionError) as error:
        orchestrator.run(
            [sys.executable, "-c", "import sys; print('password=s3cr3t'); sys.exit(3)"],
            cwd=tmp_path,
            artifact=artifact,
            artifact_name="artifacts/api.log",
            environment={},
            timeout_seconds=10,
        )
    assert error.value.artifact.path == "artifacts/api.log"
    assert "s3cr3t" not in artifact.read_text(encoding="utf-8")
    assert "exited 3" in str(error.value)


def test_subprocess_timeout_becomes_failure_evidence(tmp_path: Path) -> None:
    artifact = tmp_path / "timeout.log"
    with pytest.raises(SubprocessAssertionError, match="exited 124"):
        SubprocessOrchestrator().run(
            [
                sys.executable,
                "-c",
                "import sys,time; print('stdout diagnostic', flush=True); "
                "print('stderr diagnostic', file=sys.stderr, flush=True); time.sleep(2)",
            ],
            cwd=tmp_path,
            artifact=artifact,
            artifact_name="artifacts/timeout.log",
            environment={},
            timeout_seconds=0.01,
        )
    evidence = artifact.read_text(encoding="utf-8")
    assert "TimeoutExpired" in evidence
    assert "stdout diagnostic" in evidence
    assert "stderr diagnostic" in evidence


def test_redactor_covers_bearer_urls_and_environment(tmp_path: Path) -> None:
    redactor = Redactor.from_environment({"MY_TOKEN": "explicit", "ORDINARY": "visible"})
    rendered = redactor.text(
        "Authorization: Bearer abc123 https://user:pass@example.test "
        "token=explicit ordinary=visible"
    )
    assert "abc123" not in rendered
    assert "pass" not in rendered
    assert "explicit" not in rendered
    assert "ordinary=visible" in rendered


@pytest.mark.skipif(not hasattr(os, "chmod"), reason="executable modes are required")
def test_fixture_cli_and_neutral_aggregation(tmp_path: Path) -> None:
    output = tmp_path / "acceptance"
    assert (
        main(
            [
                "run-fixture",
                "--manifest",
                str(MANIFEST),
                "--output-root",
                str(output),
                "--source-revision",
                REVISION,
            ]
        )
        == 0
    )
    summary = output / "summary.json"
    assert (
        main(
            [
                "aggregate",
                "--manifest",
                str(MANIFEST),
                "--results-dir",
                str(output / "results"),
                "--artifacts-root",
                str(output),
                "--source-revision",
                REVISION,
                "--output",
                str(summary),
            ]
        )
        == 0
    )
    document = read_json(summary)
    assert document["status"] == "PASS"
    assert "github" not in summary.read_text(encoding="utf-8").lower()
    assert "gitlab" not in summary.read_text(encoding="utf-8").lower()


def test_failed_cli_aggregation_removes_stale_success_summary(
    matrix: ExpectedMatrix, successful_results: tuple[Path, list[Path]]
) -> None:
    output, paths = successful_results
    summary = output / "summary.json"
    write_json(summary, {"status": "PASS", "stale": True})
    result = read_json(paths[0])
    result["matrix_sha256"] = "0" * 64
    write_json(paths[0], result)
    assert (
        main(
            [
                "aggregate",
                "--manifest",
                str(MANIFEST),
                "--results-dir",
                str(output / "results"),
                "--artifacts-root",
                str(output),
                "--source-revision",
                REVISION,
                "--output",
                str(summary),
            ]
        )
        == 1
    )
    assert not summary.exists()
