# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

import copy
import json
from pathlib import Path
from typing import cast

import pytest
from conftest import MANIFEST

from d0.acceptance.canonical import ContractError, JsonObject, write_json
from d0.acceptance.cli import main
from d0.acceptance.matrix import ExpectedMatrix, configuration_id


def test_fixture_matrix_has_reviewable_exact_identities(matrix: ExpectedMatrix) -> None:
    identities = {
        (
            configuration.selection.features,
            configuration.selection.variant_map["client"],
        ): configuration.id
        for configuration in matrix.configurations
    }
    assert identities == {
        ((), "plain"): "cfg-090f88c6bc7aaeca5131c8b4a96acfecb99dbebab73c811491f157f515699efc",
        (
            ("fixture-api",),
            "plain",
        ): "cfg-f5bff6b7c44dd2a6380356d8fcb24321d8fcb8076adf1b2b7ea96365a544cf89",
        (
            ("fixture-api", "fixture-browser"),
            "styled",
        ): "cfg-c9caf6af40e6a307615345d0d124ddbe1618a72865497404405123b072c54e9b",
    }


def test_configuration_id_canonicalizes_selection_order() -> None:
    first = configuration_id(["z-feature", "a-feature"], {"z": "last", "a": "first"})
    second = configuration_id(["a-feature", "z-feature"], {"a": "first", "z": "last"})
    assert first == second
    assert len(first) == len("cfg-") + 64
    assert configuration_id(["a-feature"], {}) != configuration_id(["z-feature"], {})
    assert configuration_id([], {"ui": "one"}) != configuration_id([], {"ui": "two"})


def test_manifest_must_be_canonical_json(tmp_path: Path, matrix: ExpectedMatrix) -> None:
    path = tmp_path / "matrix.json"
    path.write_text(json.dumps(matrix.raw, sort_keys=True), encoding="utf-8")
    with pytest.raises(ContractError, match="not canonical"):
        ExpectedMatrix.load(path)


def test_manifest_rejects_duplicate_json_keys(tmp_path: Path) -> None:
    path = tmp_path / "matrix.json"
    path.write_text('{"schema_version": 1, "schema_version": 2}', encoding="utf-8")
    with pytest.raises(ContractError, match="duplicate JSON key"):
        ExpectedMatrix.load(path)


def test_manifest_count_prevents_silent_shrinkage(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    configurations = cast(list[JsonObject], raw["configurations"])
    configurations.pop()
    with pytest.raises(ContractError, match="count is 3, found 2"):
        ExpectedMatrix.from_json(raw)


def test_manifest_check_count_prevents_silent_shrinkage(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    configuration = cast(list[JsonObject], raw["configurations"])[0]
    cast(list[str], configuration["checks"]).pop()
    with pytest.raises(ContractError, match="declares 7 checks, found 6"):
        ExpectedMatrix.from_json(raw)


def test_manifest_rejects_unknown_required_feature(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    core = cast(JsonObject, packs["fixture-core"])
    cast(dict[str, JsonObject], core["checks"])["generation"]["requires_feature"] = "misspelled"
    with pytest.raises(ContractError, match="unknown required feature misspelled"):
        ExpectedMatrix.from_json(raw)


def test_variant_values_control_check_applicability(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    api = cast(JsonObject, packs["fixture-api"])
    cast(dict[str, JsonObject], api["checks"])["api-smoke"]["requires_feature"] = "plain"
    variant_matrix = ExpectedMatrix.from_json(raw)
    check = variant_matrix.checks["fixture-api/api-smoke"]
    assert [
        check.applicable(configuration.selection) for configuration in variant_matrix.configurations
    ] == [True, False, True]


def test_manifest_rejects_duplicate_configuration(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    configurations = cast(list[JsonObject], raw["configurations"])
    configurations.append(copy.deepcopy(configurations[0]))
    raw["expected_configuration_count"] = 4
    with pytest.raises(ContractError, match="duplicate configuration identity"):
        ExpectedMatrix.from_json(raw)


def test_manifest_rejects_unknown_declarative_pack_reference(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    configuration = cast(list[JsonObject], raw["configurations"])[0]
    cast(list[str], configuration["checks"])[0] = "missing-pack/missing-check"
    with pytest.raises(ContractError, match="unknown pack check reference"):
        ExpectedMatrix.from_json(raw)


def test_manifest_rejects_unsorted_features(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    configuration = cast(list[JsonObject], raw["configurations"])[2]
    configuration["features"] = ["fixture-browser", "fixture-api"]
    with pytest.raises(ContractError, match="features are not sorted"):
        ExpectedMatrix.from_json(raw)
    assert packs  # keep the mutation independent from pack parsing assertions


def test_schema_is_exact_and_rejects_unknown_fields(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    raw["quarantine"] = True
    with pytest.raises(ContractError, match="Additional properties"):
        ExpectedMatrix.from_json(raw)


def test_check_fields_are_exact_for_their_kind(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    core = cast(JsonObject, packs["fixture-core"])
    checks = cast(dict[str, JsonObject], core["checks"])
    checks["generation"]["command"] = ["not", "applicable"]
    with pytest.raises(ContractError, match="check fields"):
        ExpectedMatrix.from_json(raw)


def test_pruning_check_cannot_be_empty(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    pack = cast(JsonObject, packs["fixture-base-pruning"])
    checks = cast(dict[str, JsonObject], pack["checks"])
    checks["artifacts"]["assertions"] = []
    with pytest.raises(ContractError, match="(?i)empty|too short|minItems"):
        ExpectedMatrix.from_json(raw)


def test_pruning_check_requires_positive_and_negative_assertions(
    matrix: ExpectedMatrix,
) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    pack = cast(JsonObject, packs["fixture-base-pruning"])
    checks = cast(dict[str, JsonObject], pack["checks"])
    checks["artifacts"]["assertions"] = [{"path": "base.txt", "present": True}]
    with pytest.raises(ContractError, match="(?i)contains|too short"):
        ExpectedMatrix.from_json(raw)


def test_pruning_paths_cannot_escape_generated_source(matrix: ExpectedMatrix) -> None:
    raw = copy.deepcopy(matrix.raw)
    packs = cast(dict[str, JsonObject], raw["packs"])
    pack = cast(JsonObject, packs["fixture-base-pruning"])
    checks = cast(dict[str, JsonObject], pack["checks"])
    assertions = cast(list[JsonObject], checks["artifacts"]["assertions"])
    assertions[0]["path"] = "../outside"
    with pytest.raises(ContractError, match="unsafe path"):
        ExpectedMatrix.from_json(raw)


@pytest.mark.parametrize("shard_count", [1, 2, 3, 4, 7])
def test_shards_are_deterministic_exhaustive_and_disjoint(
    matrix: ExpectedMatrix, shard_count: int
) -> None:
    shards = [matrix.shard(index, shard_count) for index in range(shard_count)]
    flattened = [configuration.id for shard in shards for configuration in shard]
    assert len(flattened) == len(matrix.configurations)
    assert set(flattened) == {configuration.id for configuration in matrix.configurations}
    assert len(flattened) == len(set(flattened))
    for index, shard in enumerate(shards):
        assert [configuration.id for configuration in shard] == [
            configuration.id for configuration in matrix.shard(index, shard_count)
        ]


@pytest.mark.parametrize(("index", "count"), [(-1, 1), (1, 1), (0, 0)])
def test_invalid_shards_fail_closed(matrix: ExpectedMatrix, index: int, count: int) -> None:
    with pytest.raises(ContractError):
        matrix.shard(index, count)


def test_shard_cli_emits_attributable_versioned_json(
    tmp_path: Path, matrix: ExpectedMatrix, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "shard.json"
    assert (
        main(
            [
                "shard",
                "--manifest",
                str(MANIFEST),
                "--shard-index",
                "1",
                "--shard-count",
                "2",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    document = json.loads(output.read_text(encoding="utf-8"))
    assert document["schema_version"] == "d0.acceptance-shard/v1"
    assert document["matrix_sha256"] == matrix.digest
    assert document["configuration_ids"] == [
        configuration.id for configuration in matrix.shard(1, 2)
    ]
    assert capsys.readouterr().out == ""


def test_canonical_fixture_writer_round_trip(tmp_path: Path, matrix: ExpectedMatrix) -> None:
    path = tmp_path / "canonical.json"
    write_json(path, matrix.raw)
    assert path.read_bytes() == MANIFEST.read_bytes()
