# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Thin CLI contract and non-secret error behavior."""

from pathlib import Path

from conftest import write_profile
from ruamel.yaml import YAML
from typer.testing import CliRunner

from d0.cli import app
from d0.profile import ResolvedProfile

runner = CliRunner()


def test_normalize_cli_outputs_only_canonical_yaml(tmp_path: Path) -> None:
    profile = write_profile(tmp_path / "d0.yaml", ["api", "postgres"])
    result = runner.invoke(app, ["normalize", str(profile)])
    assert result.exit_code == 0, result.output
    normalized = ResolvedProfile.model_validate(YAML(typ="safe").load(result.stdout))
    assert normalized.modules == [
        "angular",
        "angular-static",
        "api",
        "core",
        "postgres",
        "redis",
        "ui-spartan",
    ]
    assert normalized.to_yaml() == result.stdout


def test_normalize_cli_can_write_a_file(tmp_path: Path) -> None:
    profile = write_profile(tmp_path / "d0.yaml", [])
    output = tmp_path / "normalized.yaml"
    result = runner.invoke(app, ["normalize", str(profile), "--output", str(output)])
    assert result.exit_code == 0, result.output
    assert ResolvedProfile.model_validate(
        YAML(typ="safe").load(output.read_text(encoding="utf-8"))
    ).modules == ["angular", "angular-static", "api", "core", "postgres", "redis", "ui-spartan"]


def test_generate_cli_accepts_an_existing_empty_directory(tmp_path: Path) -> None:
    profile = write_profile(tmp_path / "d0.yaml", [])
    destination = tmp_path / "output"
    destination.mkdir()
    result = runner.invoke(app, ["generate", str(profile), str(destination)])
    assert result.exit_code == 0, result.output
    assert "Generated " in result.stdout and " files in " in result.stdout
    assert (destination / "chart/Chart.yaml").is_file()
    assert (destination / "src/app/application.py").is_file()
    assert not (destination / "helm").exists()


def test_cli_failure_is_nonzero_actionable_and_does_not_echo_secrets(tmp_path: Path) -> None:
    profile = tmp_path / "d0.yaml"
    profile.write_text(
        "schema_version: 1\nproject: {name: sample}\nmodules: []\nsecret: never-print-me\n",
        encoding="utf-8",
    )
    destination = tmp_path / "output"
    result = runner.invoke(app, ["generate", str(profile), str(destination)])
    assert result.exit_code == 2
    assert "secret: Extra inputs are not permitted" in result.stderr
    assert "never-print-me" not in result.output
    assert not destination.exists()


def test_catalog_and_version_describe_bundled_application_modules() -> None:
    catalog = runner.invoke(app, ["catalog"])
    assert catalog.exit_code == 0
    assert "pack format: 1" in catalog.stdout
    assert "angular-static" in catalog.stdout
    assert "api" in catalog.stdout
    assert "postgres" in catalog.stdout
    assert "redis" in catalog.stdout
    version = runner.invoke(app, ["--version"])
    assert version.exit_code == 0
    assert "unsupported development build" in version.stdout
