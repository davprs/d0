# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Thin CLI/Make integration tests."""

from pathlib import Path

import pytest

from d0.deployment.__main__ import main

FIXTURES = Path("tests/fixtures/deployment")


def arguments(command: str, output: Path) -> list[str]:
    return [
        command,
        "--catalog",
        str(FIXTURES / "catalog.yaml"),
        "--overlay",
        str(FIXTURES / ("production.yaml" if command == "check-prod" else "local.yaml")),
        "--output",
        str(output),
    ]


def test_setup_cli_is_idempotent(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    output = tmp_path / "rendered"
    assert main(arguments("setup", output)) == 0
    assert main(arguments("setup", output)) == 0
    assert "0 files; 8 unchanged" in capsys.readouterr().out


def test_check_prod_cli_writes_secret_safe_offline_report(tmp_path: Path) -> None:
    report = tmp_path / "acceptance" / "production.txt"
    assert main([*arguments("check-prod", tmp_path), "--report", str(report)]) == 0
    content = report.read_text(encoding="utf-8")
    assert "PASS source-overlay" in content
    assert "PASS semantic-parity" in content
    assert "NOT_RUN live-cluster" in content
    assert "NOT_RUN overall" in content


def test_up_renders_current_artifacts_before_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []

    def record(command: list[str]) -> int:
        commands.append(command)
        return 0

    monkeypatch.setattr("d0.deployment.__main__.run_command", record)
    output = tmp_path / "rendered"
    assert main(arguments("compose-up", output)) == 0
    assert (output / "compose.yaml").is_file()
    assert commands[0][:4] == ["docker", "compose", "--project-name", "d0-local-test"]


def test_down_does_not_render_or_delete_volumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []

    def record(command: list[str]) -> int:
        commands.append(command)
        return 0

    monkeypatch.setattr("d0.deployment.__main__.run_command", record)
    output = tmp_path / "rendered"
    assert main(arguments("compose-down", output)) == 0
    assert not output.exists()
    assert commands[0][-1] == "down"
    assert "--volumes" not in commands[0]


def test_make_exposes_deployment_targets() -> None:
    makefile = Path("Makefile").read_text(encoding="utf-8")
    for target in (
        "deploy-setup",
        "check-prod",
        "compose-up",
        "compose-down",
        "helm-up",
        "helm-down",
        "deploy-rollout",
    ):
        assert f"\n{target}:" in makefile
    assert "\nsetup:\n\tuv sync --frozen" in makefile
