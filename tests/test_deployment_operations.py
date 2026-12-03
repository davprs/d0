# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Idempotent setup and non-destructive lifecycle/scheduler helpers."""

from pathlib import Path

import pytest
import yaml

from d0.deployment import DeploymentCatalog, LocalOverlay, ProductionOverlay
from d0.deployment.operations import (
    compose_command,
    compose_rollout_command,
    helm_command,
    helm_rollout_commands,
    render_host_cron,
    render_host_systemd,
    render_host_systemd_timer,
    setup_rendered,
)


def test_setup_is_atomic_idempotent_and_never_rewrites_overlay(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay, tmp_path: Path
) -> None:
    overlay_path = tmp_path / "user-owned-production.yaml"
    overlay_path.write_text("user-owned; setup must not touch this\n", encoding="utf-8")
    before = overlay_path.read_bytes()
    output = tmp_path / "rendered"
    first = setup_rendered(catalog, production_overlay, output)
    second = setup_rendered(catalog, production_overlay, output)
    assert first.written
    assert not second.written
    assert set(second.unchanged) == set(first.written)
    assert overlay_path.read_bytes() == before
    assert (output / "compose.yaml").is_file()
    assert (output / "chart" / "Chart.yaml").is_file()
    assert (output / "chart" / "templates" / "resources.yaml").is_file()
    assert (output / "operations-backup.service").is_file()
    assert (output / "operations-backup.timer").is_file()
    # Repeated setup does not duplicate YAML documents or scheduler units.
    assert (
        len(
            list(
                yaml.safe_load_all((output / "chart" / "templates" / "resources.yaml").read_text())
            )
        )
        == 23
    )


def test_compose_lifecycle_is_namespaced_and_down_retains_volumes(
    production_overlay: ProductionOverlay,
) -> None:
    path = Path("build/deployment/compose.yaml")
    up = compose_command(production_overlay, path, "up")
    down = compose_command(production_overlay, path, "down")
    assert up[:5] == ["docker", "compose", "--project-name", "d0-production-test", "--file"]
    assert up[-3:] == ["up", "--detach", "--remove-orphans"]
    assert down[-1] == "down"
    assert "--volumes" not in down
    assert "-v" not in down
    assert "rm" not in down


def test_helm_lifecycle_is_namespaced_and_rollout_is_explicit(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    up = helm_command(production_overlay, Path("chart"), "up")
    down = helm_command(production_overlay, Path("chart"), "down")
    assert up[:3] == ["helm", "upgrade", "--install"]
    assert "--create-namespace" in up
    assert down == [
        "helm",
        "uninstall",
        "d0prod",
        "--namespace",
        "d0-production-test",
    ]
    rollout = helm_rollout_commands(catalog, production_overlay, {"database", "api"})
    assert rollout[0][:5] == [
        "kubectl",
        "rollout",
        "restart",
        "deployment/d0prod-api",
        "--namespace",
    ]
    assert rollout[1][3] == "statefulset/d0prod-database"
    with pytest.raises(ValueError, match="active long-running"):
        helm_rollout_commands(catalog, production_overlay, {"backup"})


def test_compose_rollout_recreates_only_selected_services(
    catalog: DeploymentCatalog, production_overlay: ProductionOverlay
) -> None:
    command = compose_rollout_command(
        catalog, production_overlay, Path("compose.yaml"), {"api", "edge"}
    )
    assert "--force-recreate" in command
    assert "--no-deps" in command
    assert command[-2:] == ["api", "edge"]
    assert "database" not in command
    with pytest.raises(ValueError, match="active long-running"):
        compose_rollout_command(catalog, production_overlay, Path("compose.yaml"), set())


def test_external_cron_and_systemd_have_independent_overlap_and_missed_run_controls(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay, tmp_path: Path
) -> None:
    compose = tmp_path / "compose.yaml"
    cron = render_host_cron(catalog, local_overlay, compose)
    assert "CRON_TZ=UTC" in cron
    assert "0 2 * * *" in cron
    assert "--conflict-exit-code 99" in cron
    assert "/usr/bin/timeout --signal=TERM 3300s" in cron
    assert "run --rm backup" in cron
    assert "run --rm scheduler" not in cron
    service = render_host_systemd(catalog, local_overlay, compose, job_name="backup")
    timer = render_host_systemd_timer(catalog, local_overlay, job_name="backup")
    assert service.count("[Service]") == 1
    assert "SuccessExitStatus=0 99" in service
    assert "TimeoutStartSec=3300" in service
    assert timer.count("[Timer]") == 1
    assert "OnCalendar=*-*-* 02:00:00 UTC" in timer
    assert "Persistent=false" in timer
    assert "Persistent=true" not in timer


def test_setup_can_omit_host_scheduler_without_affecting_chart(
    catalog: DeploymentCatalog, local_overlay: LocalOverlay, tmp_path: Path
) -> None:
    result = setup_rendered(catalog, local_overlay, tmp_path, host_scheduler=False)
    assert not any(path.suffix in {".service", ".timer"} for path in result.written)
    assert not any(path.name == "operations.cron" for path in result.written)
    assert any(path.name == "compose.yaml" for path in result.written)
    assert any(path.name == "resources.yaml" for path in result.written)
