# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""GitHub/GitLab-neutral acceptance CLI; local Make targets call these same commands."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from d0.acceptance.canonical import ContractError, canonical_bytes
from d0.acceptance.fixtures import FixtureAdapter
from d0.acceptance.generator import GeneratorAdapter
from d0.acceptance.lifecycle import InfrastructureError, OwnershipError
from d0.acceptance.matrix import ExpectedMatrix
from d0.acceptance.redaction import Redactor
from d0.acceptance.results import AggregationError, aggregate_results, write_summary
from d0.acceptance.runner import ConfigurationRunner

_DEFAULT_MANIFEST = Path("acceptance/expected-matrix.json")
_FIXTURE_MANIFEST = Path("acceptance/fixture-matrix.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="d0-acceptance")
    subcommands = parser.add_subparsers(dest="command", required=True)

    validate = subcommands.add_parser("validate", help="validate the canonical Expected Matrix")
    validate.add_argument("--manifest", type=Path, default=_DEFAULT_MANIFEST)

    shard = subcommands.add_parser("shard", help="emit a deterministic exhaustive shard")
    shard.add_argument("--manifest", type=Path, default=_DEFAULT_MANIFEST)
    shard.add_argument("--shard-index", type=int, required=True)
    shard.add_argument("--shard-count", type=int, required=True)
    shard.add_argument("--output", type=Path)

    run = subcommands.add_parser("run-fixture", help="run fixture configurations, not app modules")
    run.add_argument("--manifest", type=Path, default=_FIXTURE_MANIFEST)
    run.add_argument("--output-root", type=Path, required=True)
    run.add_argument("--source-revision", required=True)
    run.add_argument("--shard-index", type=int, default=0)
    run.add_argument("--shard-count", type=int, default=1)
    run.add_argument(
        "--live",
        action="store_true",
        help="execute live checks instead of recording optional offline NOT_RUN evidence",
    )

    generate = subcommands.add_parser("run-generator", help="run real generator configurations")
    generate.add_argument("--manifest", type=Path, required=True)
    generate.add_argument("--output-root", type=Path, required=True)
    generate.add_argument("--source-revision", required=True)
    generate.add_argument("--shard-index", type=int, default=0)
    generate.add_argument("--shard-count", type=int, default=1)
    generate.add_argument(
        "--live", action="store_true", help="require real service and browser PASS evidence"
    )

    aggregate = subcommands.add_parser("aggregate", help="exactly aggregate all matrix results")
    aggregate.add_argument("--manifest", type=Path, default=_DEFAULT_MANIFEST)
    aggregate.add_argument("--results-dir", type=Path, required=True)
    aggregate.add_argument("--artifacts-root", type=Path, required=True)
    aggregate.add_argument("--source-revision", required=True)
    aggregate.add_argument("--output", type=Path, required=True)
    aggregate.add_argument(
        "--live", action="store_true", help="reject offline NOT_RUN evidence for live checks"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        matrix = ExpectedMatrix.load(arguments.manifest)
        if arguments.command == "validate":
            print(
                f"valid Expected Matrix {matrix.matrix_id}: "
                f"{len(matrix.configurations)} configurations, sha256={matrix.digest}"
            )
            return 0
        if arguments.command == "shard":
            configurations = matrix.shard(arguments.shard_index, arguments.shard_count)
            document = {
                "schema_version": "d0.acceptance-shard/v1",
                "matrix_sha256": matrix.digest,
                "shard_index": arguments.shard_index,
                "shard_count": arguments.shard_count,
                "configuration_ids": [configuration.id for configuration in configurations],
            }
            rendered = canonical_bytes(document)
            if arguments.output:
                arguments.output.parent.mkdir(parents=True, exist_ok=True)
                arguments.output.write_bytes(rendered)
            else:
                sys.stdout.write(rendered.decode())
            return 0
        if arguments.command in {"run-fixture", "run-generator"}:
            configurations = matrix.shard(arguments.shard_index, arguments.shard_count)
            adapter = FixtureAdapter() if arguments.command == "run-fixture" else GeneratorAdapter()
            failed = False
            for configuration in configurations:
                outcome = ConfigurationRunner(
                    matrix,
                    configuration,
                    arguments.source_revision,
                    adapter,
                    arguments.output_root,
                    live=arguments.live,
                ).run()
                failed = failed or any(
                    check.status == "FAIL" or (check.required and check.status == "NOT_RUN")
                    for check in outcome.result.checks
                )
                print(outcome.result_path)
            return 1 if failed else 0
        if arguments.command == "aggregate":
            arguments.output.unlink(missing_ok=True)
            summary = aggregate_results(
                matrix,
                sorted(arguments.results_dir.glob("*.json")),
                arguments.source_revision,
                arguments.artifacts_root,
                live=arguments.live,
            )
            write_summary(arguments.output, summary)
            print(arguments.output)
            return 0
    except (ContractError, AggregationError, InfrastructureError, OwnershipError, OSError) as error:
        print(f"acceptance error: {Redactor.from_environment().text(str(error))}", file=sys.stderr)
        return 1
    raise AssertionError(f"unhandled command: {arguments.command}")


if __name__ == "__main__":
    raise SystemExit(main())
