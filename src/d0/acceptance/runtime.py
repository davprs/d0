# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Typed, per-run overlays and ownership checks for generated live acceptance."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import yaml

from d0.deployment.overlay import LocalOverlay, TlsSettings, load_overlay

_PROJECT_LABEL = "com.docker.compose.project"
_RUN_LABEL = "d0.dev/run"


def write_overlay(overlay: LocalOverlay, output: Path) -> None:
    """Serialize a validated runtime overlay deterministically."""

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        yaml.safe_dump(overlay.model_dump(mode="json", exclude_none=True), sort_keys=False),
        encoding="utf-8",
    )


def _load_local(source: Path) -> LocalOverlay:
    loaded = load_overlay(source, expected="local")
    if not isinstance(loaded, LocalOverlay):  # pragma: no cover - discriminator guard
        raise ValueError("live acceptance requires a local overlay")
    return loaded


def _validated_copy(overlay: LocalOverlay, **updates: object) -> LocalOverlay:
    data = overlay.model_dump(mode="python")
    data.update(updates)
    return LocalOverlay.model_validate(data)


def create_runtime_overlay(source: Path, namespace: str, http_port: int, output: Path) -> None:
    """Derive unique Compose resource and application-image names from one run namespace."""

    loaded = _load_local(source)
    images = loaded.images.copy()
    prefix = f"{loaded.release}-"
    for name, image in images.items():
        if image.endswith(":local"):
            if not image.startswith(prefix):
                raise ValueError(f"local image {name} does not use the generated project prefix")
            images[name] = f"{namespace}-{image[len(prefix) : -len(':local')]}:{namespace}"
    exposures = loaded.exposures.copy()
    frontend = exposures.get("frontend")
    if frontend is not None and frontend.enabled:
        exposures["frontend"] = frontend.model_copy(update={"port": http_port})
    origins = (f"http://127.0.0.1:{http_port}",) if frontend is not None else ()
    overlay = _validated_copy(
        loaded,
        namespace=namespace,
        release=namespace,
        images=images,
        public_origins=origins,
        exposures=exposures,
    )
    write_overlay(overlay, output)


def create_exposure_overlay(
    source: Path,
    *,
    root: Path,
    https_port: int,
    allowlist: tuple[str, ...],
    certificate: Path,
    private_key: Path,
    output: Path,
) -> None:
    """Derive the HTTPS overlay from the same run identity and typed local secret files."""

    loaded = _load_local(source)
    frontend = loaded.exposures.get("frontend")
    if frontend is None or not frontend.enabled:
        raise ValueError("HTTPS acceptance requires an enabled frontend exposure")
    secrets = {
        alias: (
            reference.model_copy(
                update={"file": str(root / reference.file)} if reference.file is not None else {}
            )
        )
        for alias, reference in loaded.secrets.items()
    }
    exposures = loaded.exposures.copy()
    exposures["frontend"] = frontend.model_copy(
        update={"host": "127.0.0.1", "port": https_port, "allowlist": allowlist}
    )
    overlay = _validated_copy(
        loaded,
        secrets=secrets,
        public_origins=(f"https://d0.test:{https_port}",),
        tls=TlsSettings(
            enabled=True,
            verify=True,
            certificate_secret=f"{loaded.namespace}-frontend-tls",
            certificate_file=str(certificate),
            private_key_file=str(private_key),
        ),
        exposures=exposures,
        rollout_revision="acceptance-https-1",
    )
    write_overlay(overlay, output)


def _docker(arguments: list[str]) -> str:
    executable = shutil.which("docker")
    if executable is None:
        raise RuntimeError("Docker is required for live acceptance resource ownership checks")
    completed = subprocess.run(  # noqa: S603 - fixed Docker executable; never invokes a shell
        [executable, *arguments],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def _compose_plan(compose: Path) -> dict[str, Any]:
    document = yaml.safe_load(compose.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("name"), str):
        raise ValueError("rendered Compose file must declare its runtime namespace")
    plan: dict[str, Any] = {"namespace": document["name"]}
    for kind in ("networks", "volumes"):
        entries = document.get(kind, {})
        if not isinstance(entries, dict):
            raise ValueError(f"rendered Compose {kind} must be a mapping")
        names = []
        for key, entry in entries.items():
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                raise ValueError(f"Compose {kind} entry {key} must have an explicit runtime name")
            names.append(entry["name"])
        plan[kind] = sorted(names)
    return plan


def _load_plan(state: Path, compose: Path) -> dict[str, Any]:
    expected = _compose_plan(compose)
    recorded = json.loads(state.read_text(encoding="utf-8"))
    if recorded != expected:
        raise ValueError("runtime ownership state does not match the rendered Compose resources")
    return expected


def _resource_ids(kind: str, *, name: str | None = None, project: str | None = None) -> list[str]:
    arguments = (
        ["ps", "--all", "--quiet"]
        if kind == "containers"
        else [kind.removesuffix("s"), "ls", "--quiet"]
    )
    if name is not None:
        arguments.extend(["--filter", f"name=^{name}$"])
    if project is not None:
        arguments.extend(["--filter", f"label={_PROJECT_LABEL}={project}"])
    return [identifier for identifier in _docker(arguments).splitlines() if identifier]


def _inspect(kind: str, name: str) -> dict[str, Any]:
    singular = kind.removesuffix("s")
    document = json.loads(_docker([singular, "inspect", name]))
    if not isinstance(document, list) or len(document) != 1 or not isinstance(document[0], dict):
        raise ValueError(f"Docker returned an invalid {singular} inspection for {name}")
    return document[0]


def _labels(inspection: dict[str, Any]) -> dict[str, str]:
    labels = inspection.get("Labels")
    if labels is None:
        config = inspection.get("Config")
        labels = config.get("Labels") if isinstance(config, dict) else None
    if not isinstance(labels, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in labels.items()
    ):
        raise ValueError("Docker resource has no valid ownership labels")
    return labels


def _assert_owned(kind: str, name: str, namespace: str) -> None:
    labels = _labels(_inspect(kind, name))
    if labels.get(_PROJECT_LABEL) != namespace or labels.get(_RUN_LABEL) != namespace:
        raise ValueError(f"refusing unverified {kind.removesuffix('s')} ownership for {name}")


def preflight(compose: Path, state: Path) -> None:
    """Reject every exact-name or project-label collision before Compose can adopt it."""

    plan = _compose_plan(compose)
    namespace = plan["namespace"]
    if _resource_ids("containers", project=namespace):
        raise ValueError(f"refusing existing Compose containers for {namespace}")
    for kind in ("networks", "volumes"):
        if _resource_ids(kind, project=namespace):
            raise ValueError(f"refusing existing Compose {kind} for {namespace}")
        for name in plan[kind]:
            if _resource_ids(kind, name=name):
                raise ValueError(f"refusing to adopt existing {kind.removesuffix('s')} {name}")
    state.write_text(json.dumps(plan, sort_keys=True) + "\n", encoding="utf-8")


def verify(compose: Path, state: Path) -> None:
    """Prove all expected resources carry this run's Compose and d0 ownership labels."""

    plan = _load_plan(state, compose)
    namespace = plan["namespace"]
    containers = _resource_ids("containers", project=namespace)
    if not containers:
        raise ValueError(f"no Compose containers were created for {namespace}")
    for identifier in containers:
        _assert_owned("containers", identifier, namespace)
    for kind in ("networks", "volumes"):
        for name in plan[kind]:
            if kind == "volumes" and not _resource_ids(kind, name=name):
                # Operations-profile volumes are declared but need not be created by this run.
                continue
            _assert_owned(kind, name, namespace)


def cleanup(compose: Path, state: Path, *, owned_run: bool) -> None:
    """Remove labelled run resources, deleting volumes only for an internally owned run."""

    plan = _load_plan(state, compose)
    namespace = plan["namespace"]
    errors: list[str] = []
    foreign = False
    for kind in ("containers", "networks"):
        try:
            identifiers = _resource_ids(kind, project=namespace)
            for identifier in identifiers:
                labels = _labels(_inspect(kind, identifier))
                if labels.get(_RUN_LABEL) != namespace:
                    foreign = True
                    errors.append(f"foreign {kind.removesuffix('s')} remains: {identifier}")
        except (subprocess.CalledProcessError, ValueError) as error:
            foreign = True
            errors.append(str(error))
    if not foreign:
        try:
            _docker(
                [
                    "compose",
                    "--project-name",
                    namespace,
                    "-f",
                    str(compose),
                    "down",
                    "--remove-orphans",
                ]
            )
        except subprocess.CalledProcessError as error:
            errors.append(f"Compose down failed: {error}")
    resources_absent = not foreign
    for kind in ("containers", "networks"):
        try:
            remaining = _resource_ids(kind, project=namespace)
            if remaining:
                resources_absent = False
                errors.append(f"Compose {kind} remain for {namespace}: {', '.join(remaining)}")
        except subprocess.CalledProcessError as error:
            resources_absent = False
            errors.append(str(error))
    if owned_run and resources_absent:
        for name in plan["volumes"]:
            try:
                if not _resource_ids("volumes", name=name):
                    continue
                _assert_owned("volumes", name, namespace)
                _docker(["volume", "rm", name])
                if _resource_ids("volumes", name=name):
                    errors.append(f"owned volume remains: {name}")
            except (subprocess.CalledProcessError, ValueError) as error:
                errors.append(str(error))
    elif not owned_run:
        for name in plan["volumes"]:
            try:
                if _resource_ids("volumes", name=name):
                    _assert_owned("volumes", name, namespace)
            except (subprocess.CalledProcessError, ValueError) as error:
                errors.append(str(error))
    if errors:
        raise RuntimeError("; ".join(errors))


def _resource_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--compose", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--overlay", type=Path, required=True)
    create.add_argument("--namespace", required=True)
    create.add_argument("--http-port", type=int, required=True)
    create.add_argument("--output", type=Path, required=True)
    exposure = commands.add_parser("exposure")
    exposure.add_argument("--overlay", type=Path, required=True)
    exposure.add_argument("--root", type=Path, required=True)
    exposure.add_argument("--https-port", type=int, required=True)
    exposure.add_argument("--allowlist", nargs="+", required=True)
    exposure.add_argument("--certificate", type=Path, required=True)
    exposure.add_argument("--private-key", type=Path, required=True)
    exposure.add_argument("--output", type=Path, required=True)
    preflight_parser = commands.add_parser("preflight")
    _resource_arguments(preflight_parser)
    verify_parser = commands.add_parser("verify")
    _resource_arguments(verify_parser)
    cleanup_parser = commands.add_parser("cleanup")
    _resource_arguments(cleanup_parser)
    cleanup_parser.add_argument("--owned-run", action="store_true")
    arguments = parser.parse_args()
    if arguments.command == "create":
        create_runtime_overlay(
            arguments.overlay, arguments.namespace, arguments.http_port, arguments.output
        )
    elif arguments.command == "exposure":
        create_exposure_overlay(
            arguments.overlay,
            root=arguments.root,
            https_port=arguments.https_port,
            allowlist=tuple(arguments.allowlist),
            certificate=arguments.certificate,
            private_key=arguments.private_key,
            output=arguments.output,
        )
    elif arguments.command == "preflight":
        preflight(arguments.compose, arguments.state)
    elif arguments.command == "verify":
        verify(arguments.compose, arguments.state)
    elif arguments.command == "cleanup":
        cleanup(arguments.compose, arguments.state, owned_run=arguments.owned_run)


if __name__ == "__main__":
    main()
