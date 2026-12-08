# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Deterministic materialization and transactional, atomic generation."""

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment
from pydantic import ValidationError

from d0.catalog import Release
from d0.deployment import (
    DeploymentCatalog,
    LocalOverlay,
    ProductionOverlay,
    render_compose,
    render_helm,
    semantic_parity,
    validate_compose_artifact,
    validate_helm_artifact,
)
from d0.errors import GenerationError
from d0.merge import MergeInput, merge_documents
from d0.paths import validate_relative_path
from d0.profile import ResolvedProfile, load_profile

NORMALIZED_PROFILE_PATH = "d0.normalized.yaml"


@dataclass(frozen=True)
class GenerationResult:
    """The public generation result; file names are relative tracked-source paths."""

    destination: Path
    profile: ResolvedProfile
    files: tuple[str, ...]


def normalize_profile(path: Path, *, release: Release | None = None) -> ResolvedProfile:
    """Load and resolve one profile through the release-owned catalog."""
    active_release = release or Release.bundled()
    return active_release.normalize(load_profile(path))


_OMIT = object()


def _render_merge_value(
    value: object, *, environment: SandboxedEnvironment, profile: ResolvedProfile
) -> object:
    """Render declarative mergers and omit entries owned by inactive modules."""
    if isinstance(value, dict) and set(value) == {"$when", "value"}:
        condition = value["$when"]
        negate = isinstance(condition, str) and condition.startswith("!")
        module = condition[1:] if negate else condition
        if (module in profile.modules) == negate:
            return _OMIT
        return _render_merge_value(value["value"], environment=environment, profile=profile)
    if isinstance(value, str):
        return environment.from_string(value).render(
            profile=profile,
            project=profile.project,
            modules=profile.modules,
            dependencies=profile.dependencies,
        )
    if isinstance(value, list):
        rendered_list = [
            _render_merge_value(item, environment=environment, profile=profile) for item in value
        ]
        return [item for item in rendered_list if item is not _OMIT]
    if isinstance(value, dict):
        rendered_dict = {
            key: _render_merge_value(item, environment=environment, profile=profile)
            for key, item in value.items()
        }
        return {key: item for key, item in rendered_dict.items() if item is not _OMIT}
    return value


def materialize(profile: ResolvedProfile, release: Release) -> dict[str, str]:
    """Render every selected contribution in memory, failing before any disk output."""
    environment = SandboxedEnvironment(
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    files: dict[str, str] = {}
    origins: dict[str, str] = {}
    contributions: list[MergeInput] = []

    for name in profile.modules:
        pack = release.packs[name]
        for artifact in pack.artifacts:
            if not artifact.active(profile.modules):
                continue
            if artifact.target in files:
                raise GenerationError(
                    f"Output path '{artifact.target}' is declared by both "
                    f"'{origins[artifact.target]}' and '{name}'"
                )
            source = release.templates[(name, artifact.source)]
            try:
                template = environment.from_string(source)
                rendered = template.render(
                    profile=profile,
                    project=profile.project,
                    modules=profile.modules,
                    dependencies=profile.dependencies,
                )
            except TemplateError as error:
                raise GenerationError(
                    f"Failed to render Module Pack '{name}' template "
                    f"'{artifact.source}' for '{artifact.target}': {type(error).__name__}"
                ) from error
            rendered = rendered.replace("\r\n", "\n").replace("\r", "\n")
            if "\x00" in rendered:
                raise GenerationError(f"Rendered output '{artifact.target}' contains a NUL byte")
            if rendered and not rendered.endswith("\n"):
                rendered += "\n"
            files[artifact.target] = rendered
            origins[artifact.target] = name
        for merge in pack.merges:
            try:
                value = _render_merge_value(
                    merge.value,
                    environment=environment,
                    profile=profile,
                )
            except TemplateError as error:
                raise GenerationError(
                    f"Failed to render Module Pack '{name}' merger for "
                    f"'{merge.target}': {type(error).__name__}"
                ) from error
            contributions.append(
                MergeInput(pack=name, target=merge.target, kind=merge.kind, value=value)
            )

    for target, content in merge_documents(contributions).items():
        if target in files:
            raise GenerationError(
                f"Output path '{target}' is both an artifact and a structured merge"
            )
        files[target] = content
    files.update(_render_deployment(files))
    if NORMALIZED_PROFILE_PATH in files:
        raise GenerationError(f"Output path '{NORMALIZED_PROFILE_PATH}' is reserved by d0")
    files[NORMALIZED_PROFILE_PATH] = profile.to_yaml()
    return {target: files[target] for target in sorted(files)}


def _yaml_mapping(content: str, label: str) -> dict[str, Any]:
    data = yaml.safe_load(content)
    if not isinstance(data, dict):
        raise GenerationError(f"Generated {label} must be a YAML mapping")
    return data


def _render_deployment(files: dict[str, str]) -> dict[str, str]:
    """Materialize target artifacts exclusively through the shared deployment engine."""

    if "deploy/catalog.yaml" not in files:
        return {}
    try:
        catalog = DeploymentCatalog.model_validate(
            _yaml_mapping(files["deploy/catalog.yaml"], "deployment catalog")
        )
        local = LocalOverlay.model_validate(
            _yaml_mapping(files["deploy/overlays/local.yaml"], "local overlay")
        )
        compose = render_compose(catalog, local)
        chart = render_helm(catalog, local)
        errors = validate_compose_artifact(catalog, local, compose)
        errors.extend(validate_helm_artifact(catalog, local, chart))
        errors.extend(semantic_parity(catalog, local, compose, chart))
        if "deploy/overlays/production.example.yaml" in files:
            production = ProductionOverlay.model_validate(
                _yaml_mapping(
                    files["deploy/overlays/production.example.yaml"],
                    "production example overlay",
                )
            )
            production_compose = render_compose(catalog, production)
            production_chart = render_helm(catalog, production)
            errors.extend(validate_compose_artifact(catalog, production, production_compose))
            errors.extend(validate_helm_artifact(catalog, production, production_chart))
            errors.extend(
                semantic_parity(catalog, production, production_compose, production_chart)
            )
    except (ValidationError, ValueError, yaml.YAMLError) as error:
        raise GenerationError("Generated deployment catalog or overlays are invalid") from error
    if errors:
        raise GenerationError("Generated deployment artifacts failed audit or semantic parity")
    collisions = {
        path for path in files if path == "compose.yaml" or path.startswith(("chart/", "helm/"))
    }
    if collisions:
        raise GenerationError(
            "Packs must not hand-write deployment artifacts: " + ", ".join(sorted(collisions))
        )
    return {
        "compose.yaml": compose,
        **{f"chart/{name}": content for name, content in chart.files.items()},
    }


def _check_destination(destination: Path) -> None:
    if destination.is_symlink():
        raise GenerationError(f"Destination '{destination}' must not be a symbolic link")
    if destination.exists():
        if not destination.is_dir():
            raise GenerationError(f"Destination '{destination}' is not a directory")
        try:
            if any(destination.iterdir()):
                raise GenerationError(f"Destination '{destination}' must be empty")
        except OSError as error:
            raise GenerationError(f"Cannot inspect destination '{destination}'") from error
    parent = destination.parent
    if not parent.is_dir():
        raise GenerationError(f"Destination parent '{parent}' must already exist")


def write_atomic(files: dict[str, str], destination: Path) -> None:
    """Validate every public input path, then expose a private staging tree atomically."""
    for relative in files:
        try:
            validate_relative_path(relative)
        except ValueError as error:
            raise GenerationError(f"Invalid output path '{relative}': {error}") from error
    _check_destination(destination)
    staging: Path | None = None
    try:
        staging = Path(
            tempfile.mkdtemp(prefix=f".{destination.name}.d0-tmp-", dir=destination.parent)
        )
        for relative, content in sorted(files.items()):
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode("utf-8"))
        for directory in sorted(
            (path for path in staging.rglob("*") if path.is_dir()), reverse=True
        ):
            directory.chmod(0o755)
        staging.chmod(0o755)
        _check_destination(destination)
        os.replace(staging, destination)
        staging = None
    except GenerationError:
        raise
    except OSError as error:
        raise GenerationError(
            f"Generation failed before destination '{destination}' was committed: "
            f"{error.strerror or 'I/O error'}"
        ) from error
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def generate_project(
    profile_path: Path,
    destination: Path,
    *,
    release: Release | None = None,
) -> GenerationResult:
    """Normalize and generate into an absent or empty destination transactionally."""
    active_release = release or Release.bundled()
    profile = normalize_profile(profile_path, release=active_release)
    files = materialize(profile, active_release)
    write_atomic(files, destination)
    return GenerationResult(destination, profile, tuple(files))
