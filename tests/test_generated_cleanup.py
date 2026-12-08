# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Generated lifecycle cleanup fails closed and preserves original failures."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import write_profile

from d0.generator import generate_project


def _script(root: Path, name: str) -> str:
    generated = generate_project(write_profile(root / "d0.yaml", []), root / "generated")
    return generated.destination.joinpath(name).read_text(encoding="utf-8")


def _shell_function(script: str, name: str) -> str:
    start = script.index(f"{name}() {{")
    end = script.index("\n}\n", start) + 3
    return script[start:end]


def _cleanup_function(script: str) -> str:
    return _shell_function(script, "cleanup")


def _fake_command(directory: Path, name: str, content: str) -> None:
    path = directory / name
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _run_cleanup(
    root: Path,
    script: str,
    variables: str,
    fake_bin: Path,
    injected: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    payload = (
        "set -u\n"
        f"TEST_ROOT={root}\n"
        "export TEST_ROOT\n"
        f'artifact_root="{root}/artifacts"\n'
        'mkdir -p "$artifact_root"\n'
        f"{variables}\n"
        + (_shell_function(script, "redact_stream") if "redact_stream() {" in script else "")
        + f"\n{_cleanup_function(script)}\n"
        "trap cleanup EXIT\n"
        'exit "${ORIGINAL_STATUS:-0}"\n'
    )
    environment = os.environ.copy()
    environment.update(injected)
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    shell = shutil.which("sh")
    assert shell is not None
    return subprocess.run(  # noqa: S603 - fixed shell executing generated test cleanup
        [shell, "-c", payload],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
        env=environment,
    )


@pytest.mark.parametrize(("fail_down", "expected"), [("1", 1), ("0", 0)])
def test_compose_cleanup_requires_successful_shutdown_and_exact_absence(
    tmp_path: Path, fail_down: str, expected: int
) -> None:
    script = _script(tmp_path, "scripts/compose-test.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _fake_command(
        fake_bin,
        "docker",
        """#!/bin/sh
case "$*" in
  "compose --profile operations -f compose.yaml config --format json")
    printf '%s\n' '{
      "name": "owned",
      "networks": {"backend": {"name": "owned_backend"}},
      "volumes": {"data": {"name": "owned_data"}}
    }'
    ;;
  "compose --profile operations -f compose.yaml down --volumes --remove-orphans")
    exit "${FAIL_DOWN:-0}"
    ;;
  "compose --profile operations -f compose.yaml ps -aq") exit 0 ;;
  "network ls --format "*)
    if [ "${RESIDUAL_NETWORK:-0}" = 1 ]; then printf 'owned_backend\n'; fi
    ;;
  "volume ls --format "*) exit 0 ;;
  *) echo "unexpected docker invocation: $*" >&2; exit 2 ;;
esac
""",
    )
    work = tmp_path / "work"
    project = work / "project"
    project.mkdir(parents=True)
    (project / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    result = _run_cleanup(
        tmp_path,
        script,
        f'work="{work}"\nproject="{project}"\nremote_created=0\n',
        fake_bin,
        {"FAIL_DOWN": fail_down},
    )

    assert result.returncode == expected, result.stderr
    if fail_down == "1":
        assert "Owned Compose shutdown failed" in result.stderr
    assert not work.exists()


def test_compose_residual_resource_and_original_failure_cannot_be_hidden(tmp_path: Path) -> None:
    script = _script(tmp_path, "scripts/compose-test.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _fake_command(
        fake_bin,
        "docker",
        """#!/bin/sh
case "$*" in
  "compose --profile operations -f compose.yaml config --format json")
    printf '%s\n' '{
      "name": "owned",
      "networks": {"backend": {"name": "owned_backend"}},
      "volumes": {"backups": {"name": "owned_postgres-backups"}}
    }'
    ;;
  "compose --profile operations -f compose.yaml down --volumes --remove-orphans")
    exit "${FAIL_DOWN:-0}"
    ;;
  "compose --profile operations -f compose.yaml ps -aq") exit 0 ;;
  "network ls --format "*) printf 'owned_backend\n' ;;
  "volume ls --format "*) printf 'owned_postgres-backups\n' ;;
  *) exit 2 ;;
esac
""",
    )
    work = tmp_path / "work"
    project = work / "project"
    project.mkdir(parents=True)
    (project / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    result = _run_cleanup(
        tmp_path,
        script,
        f'work="{work}"\nproject="{project}"\nremote_created=0\n',
        fake_bin,
        {"FAIL_DOWN": "1", "ORIGINAL_STATUS": "7"},
    )

    assert result.returncode == 7
    assert "Owned Compose network remains: owned_backend" in result.stderr
    assert "Owned Compose volume remains: owned_postgres-backups" in result.stderr


def test_compose_failure_evidence_is_redacted_before_persistence(tmp_path: Path) -> None:
    script = _script(tmp_path, "scripts/compose-test.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _fake_command(
        fake_bin,
        "docker",
        """#!/bin/sh
case "$*" in
  "compose --profile operations -f compose.yaml ps -a")
    printf 'password=%s token=%s\n' "$(cat .runtime/secrets/app-runtime)" "$D0_TEST_TOKEN"
    ;;
  "compose --profile operations -f compose.yaml logs --no-color")
    printf 'runtime=%s environment=%s\n' "$(cat .runtime/secrets/app-runtime)" "$D0_TEST_TOKEN"
    ;;
  "compose --profile operations -f compose.yaml config --format json")
    printf '%s\n' '{"name":"owned","networks":{},"volumes":{}}'
    ;;
  "compose --profile operations -f compose.yaml down --volumes --remove-orphans") exit 0 ;;
  "compose --profile operations -f compose.yaml ps -aq") exit 0 ;;
  "network ls --format "*|"volume ls --format "*) exit 0 ;;
  *) echo "unexpected docker invocation: $*" >&2; exit 2 ;;
esac
""",
    )
    work = tmp_path / "work"
    project = work / "project"
    secrets = project / ".runtime/secrets"
    secrets.mkdir(parents=True)
    (project / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (secrets / "app-runtime").write_text("file-secret\n", encoding="utf-8")
    result = _run_cleanup(
        tmp_path,
        script,
        f'work="{work}"\nproject="{project}"\nremote_created=0\n',
        fake_bin,
        {"D0_TEST_TOKEN": "environment-secret", "ORIGINAL_STATUS": "9"},
    )

    assert result.returncode == 9
    for name in ("compose-failure-ps.txt", "compose-failure-logs.txt"):
        evidence = (tmp_path / "artifacts" / name).read_text()
        assert "file-secret" not in evidence
        assert "environment-secret" not in evidence
        assert "<redacted>" in evidence


def _kubernetes_fakes(fake_bin: Path, state: Path) -> None:
    _fake_command(
        fake_bin,
        "kubectl",
        """#!/bin/sh
case "$*" in
  "get namespace owned-ns --ignore-not-found -o name")
    if [ -f "$KUBE_STATE" ]; then printf 'namespace/owned-ns\n'; fi
    ;;
  "get namespace owned-ns -o jsonpath="*) printf 'run-id' ;;
  "delete namespace owned-ns --wait=true")
    if [ "${FAIL_DELETE:-0}" = 1 ]; then exit 1; fi
    rm -f "$KUBE_STATE"
    ;;
  *) echo "unexpected kubectl invocation: $*" >&2; exit 2 ;;
esac
""",
    )
    _fake_command(fake_bin, "helm", '#!/bin/sh\nexit "${FAIL_HELM:-0}"\n')
    state.touch()


@pytest.mark.parametrize(
    ("injected", "expected"),
    [
        ({}, 0),
        ({"FAIL_HELM": "1"}, 1),
        ({"FAIL_DELETE": "1"}, 1),
        ({"FAIL_HELM": "1", "ORIGINAL_STATUS": "7"}, 7),
    ],
)
def test_kubernetes_cleanup_errors_fail_even_when_namespace_disappears(
    tmp_path: Path, injected: dict[str, str], expected: int
) -> None:
    script = _script(tmp_path, "scripts/kubernetes-test.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    state = tmp_path / "namespace-present"
    _kubernetes_fakes(fake_bin, state)
    environment = dict(injected)
    environment["KUBE_STATE"] = str(state)
    result = _run_cleanup(
        tmp_path,
        script,
        'work="$TEST_ROOT/work"\nnamespace=owned-ns\nrelease=owned-release\n'
        "run_id=run-id\ncreated=1\nport_forward=\n",
        fake_bin,
        environment,
    )

    assert result.returncode == expected
    if expected == 0:
        assert not state.exists()
    if "FAIL_HELM" in injected:
        assert "Owned Helm release uninstall failed" in result.stderr


def _operations_fakes(fake_bin: Path) -> None:
    _fake_command(
        fake_bin,
        "docker",
        """#!/bin/sh
case "$*" in
  "ps -a --format "*)
    if [ -f "$TEST_ROOT/container" ]; then printf 'owned-restore\n'; fi
    ;;
  "volume ls --format "*)
    if [ -f "$TEST_ROOT/volume" ]; then printf 'owned-volume\n'; fi
    ;;
  "rm -f owned-restore")
    if [ "${FAIL_CONTAINER:-0}" = 1 ]; then exit 1; fi
    rm -f "$TEST_ROOT/container"
    ;;
  "volume rm owned-volume")
    if [ "${FAIL_VOLUME:-0}" = 1 ]; then exit 1; fi
    rm -f "$TEST_ROOT/volume"
    ;;
  *"DROP DATABASE"*)
    if [ "${FAIL_DATABASE:-0}" = 1 ]; then exit 1; fi
    rm -f "$TEST_ROOT/database"
    ;;
  *"SELECT datname"*)
    if [ -f "$TEST_ROOT/database" ]; then printf 'owned_database\n'; fi
    ;;
  *"rm -rf -- "*)
    if [ "${FAIL_REPOSITORY:-0}" = 1 ]; then exit 1; fi
    rm -f "$TEST_ROOT/repository"
    ;;
  *"test ! -e "*) test ! -e "$TEST_ROOT/repository" ;;
  *) echo "unexpected docker invocation: $*" >&2; exit 2 ;;
esac
""",
    )


@pytest.mark.parametrize(
    ("marker", "failure", "message"),
    [
        ("container", "FAIL_CONTAINER", "Owned isolated restore container cleanup failed"),
        ("volume", "FAIL_VOLUME", "Owned isolated restore volume cleanup failed"),
        ("database", "FAIL_DATABASE", "Owned private operations database cleanup failed"),
        ("repository", "FAIL_REPOSITORY", "Owned private restic repository cleanup failed"),
    ],
)
def test_operations_cleanup_injections_cannot_pass(
    tmp_path: Path, marker: str, failure: str, message: str
) -> None:
    script = _script(tmp_path, "scripts/operations-test.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _operations_fakes(fake_bin)
    (tmp_path / marker).touch()
    work = tmp_path / "work"
    work.mkdir()
    result = _run_cleanup(
        tmp_path,
        script,
        'compose="docker compose -f compose.yaml"\n'
        'work="$TEST_ROOT/work"\ndatabase=owned_database\nrepository=/repository/owned\n'
        "restore_name=owned-restore\nrestore_volume=owned-volume\n",
        fake_bin,
        {failure: "1"},
    )

    assert result.returncode == 1
    assert message in result.stderr
    assert not work.exists()


def test_operations_already_absent_resources_are_idempotent(tmp_path: Path) -> None:
    script = _script(tmp_path, "scripts/operations-test.sh")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _operations_fakes(fake_bin)
    work = tmp_path / "work"
    work.mkdir()
    result = _run_cleanup(
        tmp_path,
        script,
        'compose="docker compose -f compose.yaml"\n'
        'work="$TEST_ROOT/work"\ndatabase=owned_database\nrepository=/repository/owned\n'
        "restore_name=owned-restore\nrestore_volume=owned-volume\n",
        fake_bin,
        {},
    )

    assert result.returncode == 0, result.stderr
    assert not work.exists()
