# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Per-run generated-project overlay and resource-ownership regressions."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import write_profile

from d0.acceptance.runtime import (
    cleanup,
    create_exposure_overlay,
    create_runtime_overlay,
    preflight,
    verify,
)
from d0.deployment import load_catalog, load_overlay, render_compose
from d0.generator import generate_project


def test_exposure_rerender_retains_unique_namespace_images_and_typed_secrets(
    tmp_path: Path,
) -> None:
    root = generate_project(
        write_profile(
            tmp_path / "profile.yaml",
            ["angular-static", "ui-primeng"],
            name="acceptance-fixture",
        ),
        tmp_path / "project",
    ).destination
    runtime_overlay = tmp_path / "runtime.yaml"
    create_runtime_overlay(
        root / "deploy/overlays/local.yaml", "acceptance-fixture-run-a", 18080, runtime_overlay
    )
    exposure_overlay = tmp_path / "exposure.yaml"
    certificate = tmp_path / "tls.crt"
    private_key = tmp_path / "tls.key"
    certificate.write_text("certificate")
    private_key.write_text("private key")

    create_exposure_overlay(
        runtime_overlay,
        root=root,
        https_port=18443,
        allowlist=("127.0.0.1/32", "::1/128"),
        certificate=certificate,
        private_key=private_key,
        output=exposure_overlay,
    )

    overlay = load_overlay(exposure_overlay, expected="local")
    assert overlay.namespace == "acceptance-fixture-run-a"
    assert overlay.images["frontend"] == (
        "acceptance-fixture-run-a-frontend:acceptance-fixture-run-a"
    )
    assert overlay.public_origins == ("https://d0.test:18443",)
    assert overlay.tls.certificate_file == str(certificate)
    assert overlay.tls.private_key_file == str(private_key)
    compose = yaml.safe_load(render_compose(load_catalog(root / "deploy/catalog.yaml"), overlay))
    assert compose["name"] == "acceptance-fixture-run-a"
    assert compose["networks"]["edge"]["name"] == "acceptance-fixture-run-a_edge"
    assert compose["volumes"]["postgres-data"]["name"] == ("acceptance-fixture-run-a_postgres-data")
    assert compose["secrets"]["_d0_tls_certificate"]["file"] == str(certificate)
    assert compose["secrets"]["_d0_tls_private_key"]["file"] == str(private_key)
    assert compose["secrets"]["app-runtime"]["file"] == str(root / ".runtime/secrets/app-runtime")


def install_fake_docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "docker-state.json"
    state.write_text('{"containers": {}, "networks": {}, "volumes": {}}\n')
    executable = tmp_path / "docker"
    executable.write_text(
        """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import re
import sys
import yaml

path = Path(os.environ["D0_TEST_DOCKER_STATE"])
state = json.loads(path.read_text())
arguments = sys.argv[1:]
command = arguments[0]


def save():
    path.write_text(json.dumps(state, sort_keys=True) + "\\n")


def selected(kind):
    result = state[kind]
    filters = [
        arguments[index + 1]
        for index, value in enumerate(arguments[:-1])
        if value == "--filter"
    ]
    for expression in filters:
        if expression.startswith("name="):
            pattern = expression.removeprefix("name=")
            result = {
                name: value
                for name, value in result.items()
                if re.fullmatch(pattern.removeprefix("^").removesuffix("$"), name)
            }
        elif expression.startswith("label="):
            label, expected = expression.removeprefix("label=").split("=", 1)
            result = {
                name: value
                for name, value in result.items()
                if value.get("Labels", value.get("Config", {}).get("Labels", {})).get(
                    label
                )
                == expected
            }
    return result


if command == "ps":
    print("\\n".join(selected("containers")))
elif command in {"network", "volume"} and arguments[1] == "ls":
    print("\\n".join(selected(command + "s")))
elif command in {"container", "network", "volume"} and arguments[1] == "inspect":
    name = arguments[2]
    kind = command + "s"
    if name not in state[kind]:
        sys.exit(1)
    print(json.dumps([state[kind][name]]))
elif command == "compose" and "up" in arguments:
    project = arguments[arguments.index("--project-name") + 1]
    file_option = "--project-name"
    for option in ("-f", "--file"):
        if option in arguments:
            file_option = option
            break
    document = yaml.safe_load(Path(arguments[arguments.index(file_option) + 1]).read_text())
    project_label = "com.docker.compose.project"
    for kind in ("networks", "volumes"):
        for resource in document.get(kind, {}).values():
            name = resource["name"]
            state[kind][name] = {
                "Labels": {**resource.get("labels", {}), project_label: project}
            }
    for name, service in document["services"].items():
        state["containers"][name] = {
            "Config": {
                "Labels": {**service.get("labels", {}), project_label: project}
            }
        }
    save()
elif command == "compose" and "down" in arguments:
    if os.environ.get("D0_TEST_COMPOSE_DOWN_EXIT"):
        sys.exit(int(os.environ["D0_TEST_COMPOSE_DOWN_EXIT"]))
    project = arguments[arguments.index("--project-name") + 1]
    label = "com.docker.compose.project"
    for kind in ("containers", "networks"):
        state[kind] = {
            name: value
            for name, value in state[kind].items()
            if value.get("Labels", value.get("Config", {}).get("Labels", {})).get(label)
            != project
        }
    save()
elif command == "volume" and arguments[1] == "rm":
    state["volumes"].pop(arguments[2], None)
    save()
else:
    raise AssertionError(arguments)
""",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("D0_TEST_DOCKER_STATE", str(state))
    return state


def runtime_resources(tmp_path: Path) -> tuple[Path, Path]:
    compose = tmp_path / "compose.yaml"
    compose.write_text(
        yaml.safe_dump(
            {
                "name": "run-a",
                "networks": {"edge": {"name": "run-a_edge"}},
                "volumes": {"data": {"name": "run-a_data"}},
            },
            sort_keys=False,
        )
    )
    return compose, tmp_path / "resources.json"


def load_state(path: Path) -> dict[str, dict[str, dict[str, object]]]:
    return json.loads(path.read_text())


def seed_run(state_path: Path, *, volume_run: str = "run-a") -> None:
    state = load_state(state_path)
    labels = {"com.docker.compose.project": "run-a", "d0.dev/run": "run-a"}
    state["containers"]["container-a"] = {"Config": {"Labels": labels}}
    state["networks"]["run-a_edge"] = {"Labels": labels}
    state["volumes"]["run-a_data"] = {
        "Labels": {**labels, "d0.dev/run": volume_run},
        "Content": "sentinel bytes",
    }
    state["volumes"]["unrelated"] = {
        "Labels": {"owner": "someone-else"},
        "Content": "do not touch",
    }
    state_path.write_text(json.dumps(state, sort_keys=True) + "\n")


def test_preflight_rejects_exact_name_collision_without_mutating_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_path = install_fake_docker(tmp_path, monkeypatch)
    compose, state = runtime_resources(tmp_path)
    seed_run(state_path)
    before = state_path.read_bytes()

    with pytest.raises(ValueError, match="refusing existing Compose containers"):
        preflight(compose, state)

    assert state_path.read_bytes() == before
    assert not state.exists()


def test_preflight_rejects_an_unlabelled_exact_volume_name_without_adoption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_path = install_fake_docker(tmp_path, monkeypatch)
    compose, state = runtime_resources(tmp_path)
    resources = load_state(state_path)
    resources["volumes"]["run-a_data"] = {
        "Labels": {"owner": "someone-else"},
        "Content": "do not adopt or delete",
    }
    state_path.write_text(json.dumps(resources, sort_keys=True) + "\n")
    before = state_path.read_bytes()

    with pytest.raises(ValueError, match="refusing to adopt existing volume run-a_data"):
        preflight(compose, state)

    assert state_path.read_bytes() == before
    assert not state.exists()


@pytest.mark.parametrize("owned_run", [True, False])
def test_inactive_declared_volumes_do_not_fail_verification_or_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owned_run: bool
) -> None:
    state_path = install_fake_docker(tmp_path, monkeypatch)
    compose, state = runtime_resources(tmp_path)
    document = yaml.safe_load(compose.read_text())
    document["volumes"]["backups"] = {"name": "run-a_backups"}
    compose.write_text(yaml.safe_dump(document, sort_keys=False))
    preflight(compose, state)
    seed_run(state_path)

    verify(compose, state)
    cleanup(compose, state, owned_run=owned_run)

    resources = load_state(state_path)
    assert ("run-a_data" in resources["volumes"]) is not owned_run
    assert "run-a_backups" not in resources["volumes"]
    assert resources["volumes"]["unrelated"]["Content"] == "do not touch"


@pytest.mark.parametrize("owned_run", [True, False])
def test_cleanup_scopes_volume_deletion_to_internal_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, owned_run: bool
) -> None:
    state_path = install_fake_docker(tmp_path, monkeypatch)
    compose, state = runtime_resources(tmp_path)
    preflight(compose, state)
    seed_run(state_path)
    verify(compose, state)

    cleanup(compose, state, owned_run=owned_run)

    resources = load_state(state_path)
    assert resources["containers"] == {}
    assert resources["networks"] == {}
    assert ("run-a_data" in resources["volumes"]) is not owned_run
    assert resources["volumes"]["unrelated"]["Content"] == "do not touch"


def test_cleanup_preserves_a_volume_without_positive_run_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_path = install_fake_docker(tmp_path, monkeypatch)
    compose, state = runtime_resources(tmp_path)
    preflight(compose, state)
    seed_run(state_path, volume_run="another-run")

    with pytest.raises(RuntimeError, match="refusing unverified volume ownership"):
        cleanup(compose, state, owned_run=True)

    resources = load_state(state_path)
    assert resources["volumes"]["run-a_data"]["Content"] == "sentinel bytes"
    assert resources["volumes"]["unrelated"]["Content"] == "do not touch"


def test_injected_compose_down_failure_preserves_volumes_and_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_path = install_fake_docker(tmp_path, monkeypatch)
    compose, state = runtime_resources(tmp_path)
    preflight(compose, state)
    seed_run(state_path)
    monkeypatch.setenv("D0_TEST_COMPOSE_DOWN_EXIT", "42")

    with pytest.raises(RuntimeError, match="Compose down failed"):
        cleanup(compose, state, owned_run=True)

    resources = load_state(state_path)
    assert "container-a" in resources["containers"]
    assert "run-a_edge" in resources["networks"]
    assert resources["volumes"]["run-a_data"]["Content"] == "sentinel bytes"


def test_generated_script_cannot_pass_when_cleanup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = generate_project(
        write_profile(
            tmp_path / "profile.yaml",
            ["angular-static", "ui-primeng"],
            name="acceptance-fixture",
        ),
        tmp_path / "project",
    ).destination
    state_path = install_fake_docker(tmp_path, monkeypatch)
    make = tmp_path / "make"
    make.write_text(
        """#!/bin/sh
if [ "$1" = build ]; then
  python -m d0.deployment setup \
    --catalog deploy/catalog.yaml --overlay "$D0_RUNTIME_OVERLAY" --output .
fi
exit 0
"""
    )
    make.chmod(0o755)
    shell = tmp_path / "sh"
    shell.write_text("#!/bin/sh\nexit 0\n")
    shell.chmod(0o755)
    monkeypatch.setenv("D0_TEST_COMPOSE_DOWN_EXIT", "42")

    completed = subprocess.run(
        ["/bin/sh", "scripts/acceptance-frontend.sh"],
        cwd=root,
        env=os.environ.copy(),
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode != 0, completed.stdout + completed.stderr
    assert "all browser engines passed" not in completed.stdout
    assert "RuntimeError: Compose down failed" in completed.stderr
    resources = load_state(state_path)
    namespace = yaml.safe_load((root / "compose.yaml").read_text())["name"]
    assert resources["volumes"][f"{namespace}_postgres-data"]["Labels"]["d0.dev/run"] == (namespace)
    assert (root / f".runtime/acceptance/{namespace}/resources.json").is_file()
