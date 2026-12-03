# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Thin deployment CLI used by generated-project Make targets."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from d0.deployment.audit import check_production_paths
from d0.deployment.operations import (
    compose_command,
    compose_rollout_command,
    helm_command,
    helm_rollout_commands,
    run_command,
    setup_rendered,
)
from d0.deployment.overlay import load_catalog, load_overlay


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m d0.deployment")
    subcommands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "setup",
        "compose-up",
        "compose-down",
        "helm-up",
        "helm-down",
        "rollout",
        "check-prod",
    ):
        command = subcommands.add_parser(name)
        command.add_argument("--catalog", type=Path, required=True)
        command.add_argument("--overlay", type=Path, required=True)
        command.add_argument("--output", type=Path, default=Path("build/deployment"))
        if name == "rollout":
            command.add_argument("--target", choices=("compose", "helm"), required=True)
            command.add_argument("--service", action="append", required=True)
        if name == "check-prod":
            command.add_argument("--live", action="store_true")
            command.add_argument("--report", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == "check-prod":
        report = check_production_paths(arguments.catalog, arguments.overlay, live=arguments.live)
        report_text = report.as_text()
        sys.stdout.write(report_text)
        if arguments.report is not None:
            arguments.report.parent.mkdir(parents=True, exist_ok=True)
            arguments.report.write_text(report_text, encoding="utf-8")
        return int(report.failed)
    try:
        catalog = load_catalog(arguments.catalog)
        overlay = load_overlay(arguments.overlay)
        output: Path = arguments.output
        if arguments.command == "setup":
            result = setup_rendered(catalog, overlay, output)
            print(f"Rendered {len(result.written)} files; {len(result.unchanged)} unchanged.")
            return 0
        if arguments.command in {"compose-up", "helm-up", "rollout"}:
            # Never start or roll out stale/unvalidated production artifacts.
            setup_rendered(catalog, overlay, output)
        if arguments.command.startswith("compose-"):
            compose_action: Literal["up", "down"] = (
                "up" if arguments.command == "compose-up" else "down"
            )
            return run_command(compose_command(overlay, output / "compose.yaml", compose_action))
        if arguments.command.startswith("helm-"):
            helm_action: Literal["up", "down"] = "up" if arguments.command == "helm-up" else "down"
            return run_command(helm_command(overlay, output / "chart", helm_action))
        services = set(arguments.service)
        commands = (
            [compose_rollout_command(catalog, overlay, output / "compose.yaml", services)]
            if arguments.target == "compose"
            else helm_rollout_commands(catalog, overlay, services)
        )
        for command in commands:
            status = run_command(command)
            if status != 0:
                return status
        return 0
    except (OSError, yaml.YAMLError, ValueError, ValidationError):
        # Do not echo parser/validation input, which may contain user-owned sensitive data.
        print("Deployment input validation failed; check the catalog and overlay.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
